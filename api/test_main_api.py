"""
PHASE B6 HTTP INTEGRATION VERIFICATION SUITE: FASTAPI REST LAYER (api/test_main_api.py)

Validates both the REST endpoints (/health, /sessions/...) and the backward-compatible
/api/... routes via fastapi.testclient.TestClient:
1. Health liveness & engine readiness (/health and /api/health).
2. Session creation & retrieval for CSV & Excel uploads, plus 404 handling.
3. Upload security: unsupported extensions (415), empty uploads (400), unsafe filenames (400),
   and path-traversal / malformed session & artifact IDs.
4. Dataset preview pagination and query parameter bounds.
5. User-approved preparation, immutable version lineage, and version rollback.
6. Descriptive (B3) and inferential (B4) analysis execution with strict RFC-8259 JSON.
7. Report generation (B5) & streamed artifact downloads with SHA-256 verification and
   cross-session access isolation.
8. Integrity & provenance conflict handling (409 Conflict) for unversioned sessions,
   stale cross-stage evidence, and tampered dataset files.
"""

from __future__ import annotations

import hashlib
import io
import json
import unittest
import zipfile

import pandas as pd
from fastapi.testclient import TestClient

from api.main import PROJECT_ROOT, app


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestFastApiIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_cm = TestClient(app)
        cls.client = cls.client_cm.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_cm.__exit__(None, None, None)

    def _sample_csv_bytes(self) -> bytes:
        df = pd.DataFrame(
            {
                "Region": ["North", "North", "North", "North", "South", "South", "South", "South"],
                "Spend": [10.0, 12.0, 14.0, 16.0, 20.0, 22.0, 24.0, 26.0],
                "Revenue": [100.0, None, 130.0, 145.0, 175.0, 190.0, 210.0, 225.0],
            }
        )
        return df.to_csv(index=False).encode("utf-8")

    def test_01_health_endpoints(self):
        for route in ("/health", "/api/health"):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            json.dumps(body, allow_nan=False)
            self.assertEqual(body["status"], "ok")
            self.assertEqual(
                set(body["engines"].keys()),
                {
                    "discovery_explorer",
                    "data_preparation",
                    "descriptive_stats",
                    "method_recommender",
                    "report_exporter",
                },
            )

    def test_02_session_creation_retrieval_and_not_found(self):
        # REST CSV upload (/sessions -> 201)
        resp = self.client.post(
            "/sessions",
            files={"file": ("regional_sales.csv", self._sample_csv_bytes(), "text/csv")},
            data={"dataset_title": "Regional Sales Study"},
        )
        self.assertEqual(resp.status_code, 201)
        session = resp.json()
        sid = session["session_id"]
        self.assertTrue(sid.startswith("sess_"))
        self.assertEqual(session["dataset_title"], "Regional Sales Study")
        self.assertEqual(session["row_count"], 8)
        self.assertEqual(session["column_count"], 3)

        # Retrieval via both /sessions/{id} and /api/sessions/{id}
        for route in (f"/sessions/{sid}", f"/api/sessions/{sid}"):
            get_resp = self.client.get(route)
            self.assertEqual(get_resp.status_code, 200)
            self.assertEqual(get_resp.json()["session_id"], sid)

        # Backward-compatible Excel (.xlsx) upload (/api/sessions/from-upload)
        buf = io.BytesIO()
        pd.DataFrame({"X": [1, 2, 3], "Y": [4, 5, 6]}).to_excel(buf, index=False)
        xlsx_resp = self.client.post(
            "/api/sessions/from-upload",
            files={
                "file": (
                    "metrics.xlsx",
                    buf.getvalue(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        self.assertEqual(xlsx_resp.status_code, 200)
        self.assertEqual(xlsx_resp.json()["row_count"], 3)

        # Missing session -> 404
        missing_resp = self.client.get("/sessions/sess_00000000T000000Z_deadbeef")
        self.assertEqual(missing_resp.status_code, 404)
        self.assertIn("error", missing_resp.json())

    def test_03_upload_security_and_path_traversal_guards(self):
        # Unsupported file extension -> 415
        bad_ext = self.client.post(
            "/sessions",
            files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
        )
        self.assertEqual(bad_ext.status_code, 415)
        self.assertEqual(bad_ext.json()["error"]["code"], "UNSUPPORTED_FILE_TYPE")

        # Empty upload -> 400
        empty_resp = self.client.post(
            "/sessions",
            files={"file": ("empty.csv", b"", "text/csv")},
        )
        self.assertEqual(empty_resp.status_code, 400)
        self.assertEqual(empty_resp.json()["error"]["code"], "EMPTY_UPLOAD")

        # Path traversal filename -> 400
        traversal_upload = self.client.post(
            "/sessions",
            files={"file": ("../../evil.csv", b"a,b\n1,2\n", "text/csv")},
        )
        self.assertEqual(traversal_upload.status_code, 400)
        self.assertEqual(traversal_upload.json()["error"]["code"], "UNSAFE_FILENAME")

        # Slash-encoded path traversal in URL -> blocked by router (404)
        slash_sid = self.client.get("/sessions/..%2F..%2Fsecret")
        self.assertEqual(slash_sid.status_code, 404)

        # Malformed session_id -> 400
        bad_sid = self.client.get("/sessions/sess_invalid..id")
        self.assertEqual(bad_sid.status_code, 400)
        self.assertEqual(bad_sid.json()["error"]["code"], "INVALID_SESSION_ID")

    def test_04_preview_pagination(self):
        create_resp = self.client.post(
            "/sessions",
            files={"file": ("paginated.csv", self._sample_csv_bytes(), "text/csv")},
        )
        self.assertEqual(create_resp.status_code, 201)
        sid = create_resp.json()["session_id"]

        page1 = self.client.get(f"/sessions/{sid}/preview", params={"offset": 0, "limit": 3})
        self.assertEqual(page1.status_code, 200)
        p1_data = page1.json()
        self.assertEqual(p1_data["total_rows"], 8)
        self.assertEqual(p1_data["offset"], 0)
        self.assertEqual(p1_data["limit"], 3)
        self.assertEqual(len(p1_data["rows"]), 3)

        page2 = self.client.get(f"/api/sessions/{sid}/preview", params={"offset": 6, "limit": 5})
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.json()["rows"]), 2)

        # Out-of-bounds query param -> 422
        invalid_limit = self.client.get(f"/sessions/{sid}/preview", params={"offset": 0, "limit": 5000})
        self.assertEqual(invalid_limit.status_code, 422)

    def test_05_end_to_end_b1_to_b5_workflow_and_artifact_streaming(self):
        # 1. Create session (B1)
        create_resp = self.client.post(
            "/sessions",
            files={"file": ("e2e_study.csv", self._sample_csv_bytes(), "text/csv")},
            data={"dataset_title": "End-to-End Empirical Study"},
        )
        self.assertEqual(create_resp.status_code, 201)
        sid = create_resp.json()["session_id"]

        # 2. Request cleaning recommendations & apply user-approved plan (B2)
        rec_resp = self.client.get(f"/sessions/{sid}/prepare/recommend")
        self.assertEqual(rec_resp.status_code, 200)
        self.assertTrue(rec_resp.json()["requires_explicit_user_approval"])

        prep_resp = self.client.post(
            f"/sessions/{sid}/prepare",
            json={
                "missing_rules": [
                    {"column": "Revenue", "strategy": "impute_mean"},
                ]
            },
        )
        self.assertEqual(prep_resp.status_code, 200)
        prep_data = prep_resp.json()
        v2_id = prep_data["version_record"]["version_id"]
        self.assertEqual(prep_data["diff"]["total_imputed_cells"], 1)

        # Check versions endpoint
        vers_resp = self.client.get(f"/sessions/{sid}/versions")
        self.assertEqual(vers_resp.status_code, 200)
        vers_data = vers_resp.json()
        self.assertEqual(vers_data["current_version_id"], v2_id)
        self.assertEqual(vers_data["total_versions"], 2)
        v1_id = vers_data["versions"][0]["version_id"]

        # 3. Run descriptive analysis (B3)
        desc_resp = self.client.post(
            f"/sessions/{sid}/descriptive",
            json={
                "selected_variables": ["Region", "Spend", "Revenue"],
                "include_charts": True,
            },
        )
        self.assertEqual(desc_resp.status_code, 200)
        desc_data = desc_resp.json()
        json.dumps(desc_data, allow_nan=False)
        self.assertEqual(desc_data["provenance"]["dataset_version_id"], v2_id)
        self.assertTrue(desc_data["provenance"]["sha256_verified"])

        # 4. Run inferential recommendations & user-selected methods (B4)
        inf_rec_resp = self.client.get(
            f"/sessions/{sid}/analysis/recommend",
            params={"research_question": "Does spend correlate with revenue across regions?"},
        )
        self.assertEqual(inf_rec_resp.status_code, 200)
        self.assertTrue(inf_rec_resp.json()["requires_user_selection"])

        inf_resp = self.client.post(
            f"/sessions/{sid}/inferential",
            json={
                "selected_methods": [
                    {
                        "method_id": "correlation_analysis",
                        "parameters": {"variables": ["Spend", "Revenue"]},
                    },
                    {
                        "method_id": "group_comparison_parametric",
                        "parameters": {"group_variable": "Region", "outcome_variable": "Revenue"},
                    },
                ],
                "alpha": 0.05,
            },
        )
        self.assertEqual(inf_resp.status_code, 200)
        inf_data = inf_resp.json()
        json.dumps(inf_data, allow_nan=False)
        self.assertEqual(inf_data["provenance"]["dataset_version_id"], v2_id)
        self.assertEqual(len(inf_data["results"]), 2)

        # 5. Export reproducible report bundle (B5)
        export_resp = self.client.post(
            f"/sessions/{sid}/export",
            json={
                "report_title": "HTTP End-to-End Empirical Report",
                "author_name": "Dorathy Dominic",
                "research_question": "Does marketing spend correlate with regional revenue?",
                "formats": ["markdown", "html", "json", "zip"],
                "include_dataset_snapshot_in_zip": True,
                "descriptive_results": desc_data,
                "inferential_results": inf_data,
            },
        )
        self.assertEqual(export_resp.status_code, 201, export_resp.text)
        export_data = export_resp.json()
        json.dumps(export_data, allow_nan=False)
        self.assertTrue(export_data["provenance"]["sha256_verified"])
        self.assertTrue(export_data["provenance"]["includes_b3_descriptive"])
        self.assertTrue(export_data["provenance"]["includes_b4_inferential"])
        self.assertEqual(len(export_data["artifacts"]), 4)

        for art in export_data["artifacts"]:
            self.assertNotIn("relative_path", art)
            self.assertIn("artifact_id", art)
            self.assertIn("download_url", art)

        # 6. Stream and verify every artifact download
        expected_media = {
            "markdown": "text/markdown",
            "html": "text/html",
            "json": "application/json",
            "zip": "application/zip",
        }
        for art in export_data["artifacts"]:
            dl_resp = self.client.get(art["download_url"])
            self.assertEqual(dl_resp.status_code, 200)
            self.assertIn(expected_media[art["format"]], dl_resp.headers["content-type"])
            self.assertEqual(dl_resp.headers["x-checksum-sha256"], art["sha256_checksum"])
            self.assertEqual(_sha256_bytes(dl_resp.content), art["sha256_checksum"])
            self.assertEqual(len(dl_resp.content), art["size_bytes"])

            if art["format"] == "html":
                html_str = dl_resp.content.decode("utf-8")
                self.assertIn("window.Plotly = Plotly;", html_str)
                self.assertIn("Plotly.newPlot(", html_str)
            elif art["format"] == "zip":
                with zipfile.ZipFile(io.BytesIO(dl_resp.content), "r") as zf:
                    self.assertIsNone(zf.testzip())
                    self.assertIn("bundle_inventory.json", zf.namelist())

        # Cross-session artifact isolation check -> 404
        other_resp = self.client.post(
            "/sessions",
            files={"file": ("other.csv", b"a,b\n1,2\n3,4\n", "text/csv")},
        )
        other_sid = other_resp.json()["session_id"]
        first_art_id = export_data["artifacts"][0]["artifact_id"]
        cross_dl = self.client.get(f"/sessions/{other_sid}/exports/{first_art_id}")
        self.assertEqual(cross_dl.status_code, 404)

        # Slash-encoded traversal in artifact_id -> 404, malformed artifact_id -> 400
        slash_art = self.client.get(f"/sessions/{sid}/exports/..%2F..%2Fsecret__json")
        self.assertEqual(slash_art.status_code, 404)
        bad_art = self.client.get(f"/sessions/{sid}/exports/export_bad..id__json")
        self.assertEqual(bad_art.status_code, 400)
        self.assertEqual(bad_art.json()["error"]["code"], "INVALID_ARTIFACT_ID")

        # 7. Rollback to baseline v1 (B2)
        rb_resp = self.client.post(
            f"/sessions/{sid}/rollback",
            json={"target_version_id": v1_id},
        )
        self.assertEqual(rb_resp.status_code, 200)
        self.assertEqual(rb_resp.json()["current_version_id"], v1_id)

    def test_06_integrity_and_provenance_conflict_handling(self):
        create_resp = self.client.post(
            "/sessions",
            files={"file": ("conflict_test.csv", self._sample_csv_bytes(), "text/csv")},
        )
        sid = create_resp.json()["session_id"]

        # 1. Exporting an unversioned session -> 409 Conflict
        unversioned_export = self.client.post(
            f"/sessions/{sid}/export",
            json={"report_title": "Unversioned Export Attempt", "formats": ["json"]},
        )
        self.assertEqual(unversioned_export.status_code, 409)
        self.assertEqual(unversioned_export.json()["error"]["code"], "INTEGRITY_OR_PROVENANCE_CONFLICT")

        # 2. Compute B4 on v1, advance to v2, then export v2 with stale v1 B4 evidence -> 409
        inf_v1 = self.client.post(
            f"/sessions/{sid}/inferential",
            json={
                "selected_methods": [
                    {"method_id": "correlation_analysis", "parameters": {"variables": ["Spend", "Revenue"]}}
                ]
            },
        ).json()

        prep_v2 = self.client.post(
            f"/sessions/{sid}/prepare",
            json={"missing_rules": [{"column": "Revenue", "strategy": "impute_mean"}]},
        ).json()
        v2_table_rel = prep_v2["version_record"]["table_path"]

        stale_export = self.client.post(
            f"/sessions/{sid}/export",
            json={
                "report_title": "Stale Evidence Export",
                "formats": ["json"],
                "inferential_results": inf_v1,
            },
        )
        self.assertEqual(stale_export.status_code, 409)

        # 3. Tamper with active v2 dataset file on disk -> 409 Conflict on export
        v2_abs = PROJECT_ROOT / v2_table_rel
        v2_abs.write_text("Region,Spend,Revenue\nHack,999,999\n", encoding="utf-8")

        tampered_export = self.client.post(
            f"/sessions/{sid}/export",
            json={"report_title": "Tampered Export", "formats": ["json"]},
        )
        self.assertEqual(tampered_export.status_code, 409)


if __name__ == "__main__":
    unittest.main(verbosity=2)