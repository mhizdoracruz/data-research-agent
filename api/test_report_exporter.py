"""
PHASE B5 VERIFICATION SUITE: REPRODUCIBLE RESEARCH REPORT & ARTIFACT EXPORTER
(api/test_report_exporter.py)

Validates:
1. End-to-end multi-format export (Markdown, self-contained offline Plotly HTML, strict
   RFC-8259 JSON audit manifest, and SHA-256-verified ZIP bundle) across B1–B4 outputs.
2. Strict read-only invariant: discovers real B1 persisted session metadata on disk and
   verifies unchanged bytes & SHA-256 hashes for session metadata, active B2 version files,
   ancestor version files, and preparation artifacts, plus zero side effects when rejecting
   unversioned sessions.
3. Full B2 version-lineage SHA-256 verification (detecting tampering in both active and
   ancestor immutable versions).
4. Cross-stage evidence validation rejecting B3/B4 payloads with missing/mismatched
   provenance.session_id, missing/mismatched row_count_loaded, mismatched dataset_version_id,
   mismatched SHA-256, unverified flags, or unknown columns in B3 summaries or B4 parameters.
5. RFC-8259 NaN/Inf sanitization and atomic file-write / cleanup hygiene.
"""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import pandas as pd

from api.data_preparation import CleaningPlanSpec, InteractiveDataPreparer, MissingValueRule
from api.descriptive_stats import PlotlyChartSpec
from api.discovery_explorer import DatasetSession, InteractiveDatasetExplorer
from api.method_recommender import (
    MethodExecutionSpec,
    StatisticalExecutionRequest,
    UserControlledAnalysisEngine,
)
from api.report_exporter import (
    ReportExportRequest,
    ReproducibleReportExporter,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _discover_persisted_session_metadata_files(
    explorer: InteractiveDatasetExplorer, session: DatasetSession
) -> list[Path]:
    """Locate the real B1 persisted session metadata JSON file(s) created by InteractiveDatasetExplorer."""
    session_dir = (PROJECT_ROOT / session.working_table_path).parent
    candidates: set[Path] = set()

    if session_dir.is_dir():
        for p in session_dir.rglob("*.json"):
            if "exports" not in p.parts:
                candidates.add(p.resolve())

    if session_dir.parent.is_dir():
        for p in session_dir.parent.glob(f"*{session.session_id}*.json"):
            candidates.add(p.resolve())

    for val in vars(explorer).values():
        if isinstance(val, (str, Path)):
            base = Path(val)
            if not base.is_absolute():
                base = PROJECT_ROOT / base
            if base.is_dir():
                for p in base.glob(f"*{session.session_id}*.json"):
                    candidates.add(p.resolve())

    verified_meta_files: list[Path] = []
    for p in sorted(candidates):
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="ignore")
            if session.session_id in text:
                verified_meta_files.append(p)
    return verified_meta_files


def _snapshot_tree_with_hashes(directory: Path) -> dict[Path, tuple[bytes, str]]:
    """Capture exact bytes and SHA-256 hashes of all existing files under a directory."""
    snap: dict[Path, tuple[bytes, str]] = {}
    for p in sorted(directory.rglob("*")):
        if p.is_file():
            raw = p.read_bytes()
            snap[p.resolve()] = (raw, _sha256_bytes(raw))
    return snap


class TestPhaseB5ReportExporter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.preparer = InteractiveDataPreparer(explorer=cls.explorer)
        cls.analysis_engine = UserControlledAnalysisEngine(explorer=cls.explorer, preparer=cls.preparer)
        cls.exporter = ReproducibleReportExporter(explorer=cls.explorer)

    def _build_verified_b3_payload(self, session_id: str, version_rec) -> dict:
        return {
            "session_id": session_id,
            "generated_at_utc": "2026-11-26T20:00:00+00:00",
            "provenance": {
                "session_id": session_id,
                "dataset_version_id": version_rec.version_id,
                "dataset_table_path": version_rec.table_path,
                "dataset_sha256": version_rec.sha256_checksum,
                "sha256_verified": True,
                "row_count_loaded": version_rec.row_count,
            },
            "numeric_summaries": [
                {
                    "variable": "Revenue",
                    "count": version_rec.row_count,
                    "mean": 150.0,
                    "std": 45.2,
                    "median": 148.0,
                }
            ],
            "categorical_summaries": [
                {
                    "variable": "Region",
                    "frequencies": [
                        {"Category": "North", "Count": 4, "Pct": 50.0},
                        {"Category": "South", "Count": 4, "Pct": 50.0},
                    ],
                }
            ],
            "charts": [
                PlotlyChartSpec(
                    chart_id="b3_rev_dist",
                    chart_type="bar_frequency",
                    title="Revenue by Observation",
                    subtitle="Descriptive baseline distribution",
                    variables_used=["Region", "Revenue"],
                    original_point_count=version_rec.row_count,
                    plotted_point_count=version_rec.row_count,
                    data=[{"type": "bar", "x": ["North", "South"], "y": [140.0, 160.0]}],
                    layout={"title": "Revenue Overview"},
                ).model_dump()
            ],
            "warnings": [],
        }

    def test_01_end_to_end_multi_format_export_and_offline_plotly_html(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b5_e2e.csv"
            pd.DataFrame(
                {
                    "Region": ["North", "North", "North", "North", "South", "South", "South", "South"],
                    "Spend": [10.0, 12.0, 14.0, 16.0, 20.0, 22.0, 24.0, 26.0],
                    "Revenue": [100.0, None, 130.0, 145.0, 175.0, 190.0, 210.0, 225.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            prep = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(missing_rules=[MissingValueRule(column="Revenue", strategy="impute_mean")]),
            )
            v2 = prep.version_record

            b4_resp = self.analysis_engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="correlation_analysis",
                            parameters={"variables": ["Spend", "Revenue"]},
                        ),
                        MethodExecutionSpec(
                            method_id="group_comparison_parametric",
                            parameters={"group_variable": "Region", "outcome_variable": "Revenue"},
                        ),
                    ],
                    alpha=0.05,
                ),
            )
            b3_payload = self._build_verified_b3_payload(session.session_id, v2)

            reloaded_before = self.explorer.load_session(session.session_id)
            meta_files = _discover_persisted_session_metadata_files(self.explorer, reloaded_before)
            self.assertGreaterEqual(len(meta_files), 1)
            meta_snapshots = {p: (p.read_bytes(), _sha256_file(p)) for p in meta_files}

            session_dir = (PROJECT_ROOT / reloaded_before.working_table_path).parent
            pre_existing_files = _snapshot_tree_with_hashes(session_dir)
            self.assertGreaterEqual(len(pre_existing_files), 3)
            for ver in reloaded_before.version_history:
                self.assertIn((PROJECT_ROOT / ver.table_path).resolve(), pre_existing_files)

            export_resp = self.exporter.export_research_report(
                session_id=session.session_id,
                request=ReportExportRequest(
                    report_title="Regional Spend & Revenue Empirical Study",
                    author_name="Dorathy Dominic",
                    research_question="Does marketing spend correlate with regional revenue?",
                    executive_notes="Includes <script>alert('xss')</script> sanitization check.",
                    formats=["markdown", "html", "json", "zip"],
                    include_dataset_snapshot_in_zip=True,
                ),
                descriptive_results=b3_payload,
                inferential_results=b4_resp,
            )

            # Verify strict RFC-8259 response serialization
            raw_resp_json = json.dumps(export_resp.model_dump(), allow_nan=False)
            self.assertIn(v2.version_id, raw_resp_json)
            self.assertTrue(export_resp.provenance.sha256_verified)
            self.assertEqual(export_resp.provenance.lineage_versions_verified, len(reloaded_before.version_history))
            self.assertEqual(len(export_resp.artifacts), 4)

            # Verify all 4 generated artifacts exist and match SHA-256 + byte sizes
            artifact_map = {a.format: a for a in export_resp.artifacts}
            for fmt in ("markdown", "html", "json", "zip"):
                self.assertIn(fmt, artifact_map)
                art = artifact_map[fmt]
                art_abs = PROJECT_ROOT / art.relative_path
                self.assertTrue(art_abs.is_file())
                self.assertEqual(art_abs.stat().st_size, art.size_bytes)
                self.assertEqual(_sha256_file(art_abs), art.sha256_checksum)

            # Inspect Markdown report content
            md_text = (PROJECT_ROOT / artifact_map["markdown"].relative_path).read_text(encoding="utf-8")
            self.assertIn("# Regional Spend & Revenue Empirical Study", md_text)
            self.assertIn(v2.sha256_checksum, md_text)
            self.assertIn("Exploratory & Descriptive Statistics (Phase B3)", md_text)
            self.assertIn("Inferential & Econometric Analysis (Phase B4", md_text)

            # Inspect self-contained offline Plotly HTML report
            html_text = (PROJECT_ROOT / artifact_map["html"].relative_path).read_text(encoding="utf-8")
            self.assertIn("<!DOCTYPE html>", html_text)
            self.assertNotIn('src="https://cdn.plot.ly', html_text)
            self.assertNotIn("src='https://cdn.plot.ly", html_text)
            self.assertIn("window.Plotly = Plotly;", html_text)
            self.assertIn("Plotly.newPlot(", html_text)
            self.assertNotIn("<script>alert('xss')</script>", html_text)
            self.assertIn("&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;", html_text)

            # Inspect JSON audit manifest
            json_text = (PROJECT_ROOT / artifact_map["json"].relative_path).read_text(encoding="utf-8")
            manifest = json.loads(json_text)
            json.dumps(manifest, allow_nan=False)
            self.assertEqual(manifest["provenance"]["active_version_id"], v2.version_id)
            self.assertEqual(len(manifest["version_lineage"]), 2)

            # Inspect verified ZIP bundle & bundle_inventory.json
            zip_abs = PROJECT_ROOT / artifact_map["zip"].relative_path
            with zipfile.ZipFile(zip_abs, mode="r") as zf:
                self.assertIsNone(zf.testzip())
                namelist = zf.namelist()
                self.assertEqual(len(namelist), len(set(namelist)))
                names = set(namelist)
                expected_members = {
                    "research_report.md",
                    "research_report.html",
                    "audit_manifest.json",
                    "bundle_inventory.json",
                    f"dataset_{v2.version_id}.csv",
                }
                self.assertEqual(names, expected_members)
                inv = json.loads(zf.read("bundle_inventory.json").decode("utf-8"))
                self.assertEqual(inv["artifact_count"], 4)
                for item in inv["artifacts"]:
                    member_bytes = zf.read(item["arcname"])
                    self.assertEqual(_sha256_bytes(member_bytes), item["sha256_checksum"])

            # Verify unchanged bytes and SHA-256 hashes for persisted session metadata & all B1-B4 files
            for meta_path, (meta_bytes, meta_sha) in meta_snapshots.items():
                self.assertTrue(meta_path.is_file())
                self.assertEqual(meta_path.read_bytes(), meta_bytes)
                self.assertEqual(_sha256_file(meta_path), meta_sha)

            for orig_path, (orig_bytes, orig_sha) in pre_existing_files.items():
                self.assertTrue(orig_path.is_file())
                self.assertEqual(orig_path.read_bytes(), orig_bytes)
                self.assertEqual(_sha256_file(orig_path), orig_sha)

    def test_02_rejects_unversioned_session_without_mutating_state(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b5_unversioned.csv"
            pd.DataFrame({"A": [1.0, 2.0, 3.0], "B": [4.0, 5.0, 6.0]}).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            meta_files = _discover_persisted_session_metadata_files(self.explorer, session)
            self.assertGreaterEqual(len(meta_files), 1)
            meta_snapshots = {p: (p.read_bytes(), _sha256_file(p)) for p in meta_files}

            session_dir = (PROJECT_ROOT / session.working_table_path).parent
            pre_existing_files = _snapshot_tree_with_hashes(session_dir)
            exports_root = session_dir / "exports"
            exports_before = set(exports_root.iterdir()) if exports_root.exists() else set()

            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(formats=["markdown"]),
                )

            for meta_path, (meta_bytes, meta_sha) in meta_snapshots.items():
                self.assertEqual(meta_path.read_bytes(), meta_bytes)
                self.assertEqual(_sha256_file(meta_path), meta_sha)
            self.assertEqual(_snapshot_tree_with_hashes(session_dir), pre_existing_files)
            exports_after = set(exports_root.iterdir()) if exports_root.exists() else set()
            self.assertEqual(exports_after, exports_before)

    def test_03_rejects_tampered_b2_version_lineage(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b5_tamper_lineage.csv"
            pd.DataFrame(
                {
                    "X": [1.0, 2.0, 3.0, 4.0, 5.0],
                    "Y": [10.0, None, 30.0, 40.0, 50.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(missing_rules=[MissingValueRule(column="Y", strategy="impute_mean")]),
            )
            reloaded = self.explorer.load_session(session.session_id)
            v1_abs = PROJECT_ROOT / reloaded.version_history[0].table_path

            # Tamper with ancestor v1 file; full lineage check must reject export
            v1_abs.write_text("X,Y\n999.0,999.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(formats=["json"]),
                )

    def test_04_rejects_mismatched_or_unverified_b3_and_b4_evidence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b5_mismatch.csv"
            pd.DataFrame(
                {
                    "X": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                    "Y": [2.0, None, 6.0, 8.0, 10.0, 12.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            # Execute B4 on baseline v1
            b4_on_v1 = self.analysis_engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(method_id="correlation_analysis", parameters={"variables": ["X", "Y"]})
                    ]
                ),
            )

            # Advance session to v2
            prep = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(missing_rules=[MissingValueRule(column="Y", strategy="impute_mean")]),
            )
            v2 = prep.version_record
            b4_on_v2 = self.analysis_engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(method_id="correlation_analysis", parameters={"variables": ["X", "Y"]})
                    ]
                ),
            )

            # 1. Reject B4 computed on v1 when active version is v2
            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(formats=["json"]),
                    inferential_results=b4_on_v1,
                )

            # 2. Reject B4 with missing/mismatched provenance.session_id
            bad_b4_prov_sid = copy.deepcopy(b4_on_v2.model_dump())
            bad_b4_prov_sid["provenance"]["session_id"] = "sess_wrong_id"
            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(formats=["json"]),
                    inferential_results=bad_b4_prov_sid,
                )

            # 3. Reject B4 with mismatched row_count_loaded
            bad_b4_rows = copy.deepcopy(b4_on_v2.model_dump())
            bad_b4_rows["provenance"]["row_count_loaded"] = 999
            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(formats=["json"]),
                    inferential_results=bad_b4_rows,
                )

            # 4. Reject B4 referencing unknown column in parameters_used
            bad_b4_param = copy.deepcopy(b4_on_v2.model_dump())
            bad_b4_param["results"][0]["parameters_used"] = {"variables": ["X", "NON_EXISTENT_VAR"]}
            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(formats=["json"]),
                    inferential_results=bad_b4_param,
                )

            # 5. Reject B3 with unverified checksum flag
            bad_b3_flag = self._build_verified_b3_payload(session.session_id, v2)
            bad_b3_flag["categorical_summaries"] = []
            bad_b3_flag["charts"] = []
            bad_b3_flag["numeric_summaries"][0]["variable"] = "Y"
            bad_b3_flag["provenance"]["sha256_verified"] = False
            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(formats=["json"]),
                    descriptive_results=bad_b3_flag,
                )

            # 6. Reject B3 referencing unknown column
            bad_b3_col = self._build_verified_b3_payload(session.session_id, v2)
            bad_b3_col["categorical_summaries"] = []
            bad_b3_col["charts"] = []
            bad_b3_col["numeric_summaries"][0]["variable"] = "NON_EXISTENT_COL"
            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(formats=["json"]),
                    descriptive_results=bad_b3_col,
                )

            # Verify failed exports left zero incomplete export directories behind
            session_dir = (PROJECT_ROOT / v2.table_path).parent.parent
            exports_root = session_dir / "exports"
            if exports_root.exists():
                self.assertEqual(list(exports_root.iterdir()), [])

    def test_05_sanitizes_nan_inf_and_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b5_nan_sanitize.csv"
            pd.DataFrame(
                {
                    "X": [1.0, 2.0, 3.0, 4.0, 5.0],
                    "Y": [5.0, 5.0, 5.0, 5.0, 5.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            prep = self.preparer.apply_cleaning_plan(session.session_id, CleaningPlanSpec())
            v2 = prep.version_record

            b3_with_nan = self._build_verified_b3_payload(session.session_id, v2)
            b3_with_nan["numeric_summaries"] = [
                {"variable": "Y", "count": 5, "mean": 5.0, "std": 0.0, "cv": float("nan"), "skew": float("inf")}
            ]
            b3_with_nan["categorical_summaries"] = []
            b3_with_nan["charts"] = []

            export_resp = self.exporter.export_research_report(
                session_id=session.session_id,
                request=ReportExportRequest(formats=["json", "markdown"]),
                descriptive_results=b3_with_nan,
            )

            json_abs = PROJECT_ROOT / next(a.relative_path for a in export_resp.artifacts if a.format == "json")
            manifest = json.loads(json_abs.read_text(encoding="utf-8"))
            summary_row = manifest["descriptive_analysis"]["numeric_summaries"][0]
            self.assertIsNone(summary_row["cv"])
            self.assertIsNone(summary_row["skew"])

            leftover_temps = list(json_abs.parent.glob(".tmp_*"))
            self.assertEqual(leftover_temps, [])

    def test_06_native_docx_word_export_and_zip_bundling(self) -> None:
        from docx import Document

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b5_docx.csv"
            pd.DataFrame(
                {
                    "Region": ["North", "North", "North", "North", "South", "South", "South", "South"],
                    "Spend": [10.0, 12.0, 14.0, 16.0, 20.0, 22.0, 24.0, 26.0],
                    "Revenue": [100.0, None, 130.0, 145.0, 175.0, 190.0, 210.0, 225.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            prep = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(missing_rules=[MissingValueRule(column="Revenue", strategy="impute_mean")]),
            )
            v2 = prep.version_record

            b4_resp = self.analysis_engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="correlation_analysis",
                            parameters={"variables": ["Spend", "Revenue"]},
                        ),
                    ],
                    alpha=0.05,
                ),
            )
            b3_payload = self._build_verified_b3_payload(session.session_id, v2)

            resp = self.exporter.export_research_report(
                session_id=session.session_id,
                request=ReportExportRequest(
                    report_title="v1.1 Word Export Verification",
                    author_name="Research Analyst",
                    research_question="Does native Word export include formatted schema, descriptive, and statistical tables?",
                    executive_notes="Automated v1.1 verification test.",
                    formats=["docx", "zip"],
                    include_dataset_snapshot_in_zip=False,
                ),
                descriptive_results=b3_payload,
                inferential_results=b4_resp,
            )

            fmt_map = {a.format: a for a in resp.artifacts}
            self.assertIn("docx", fmt_map)
            self.assertIn("zip", fmt_map)

            docx_abs = (PROJECT_ROOT / fmt_map["docx"].relative_path).resolve()
            self.assertTrue(docx_abs.is_file())
            parsed_doc = Document(str(docx_abs))
            full_text = "\n".join(p.text for p in parsed_doc.paragraphs)
            self.assertIn("v1.1 Word Export Verification", full_text)
            self.assertIn("Research Analyst", full_text)
            self.assertGreaterEqual(len(parsed_doc.tables), 4)

            zip_abs = (PROJECT_ROOT / fmt_map["zip"].relative_path).resolve()
            with zipfile.ZipFile(zip_abs, "r") as zf:
                self.assertIsNone(zf.testzip())
                self.assertIn("research_report.docx", set(zf.namelist()))


    def test_07_statistical_validation_and_cross_format_report_fidelity(self) -> None:
        from docx import Document
        from api.descriptive_stats import DescriptiveAnalysisRequest, DescriptiveStatsEngine

        desc_engine = DescriptiveStatsEngine(explorer=self.explorer)

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "fidelity_study.csv"
            pd.DataFrame(
                {
                    "Sector": ["Tech", "Tech", "Tech", "Energy", "Energy", "Energy"],
                    "RD_Spend": [10.0, 20.0, 30.0, 15.0, 25.0, 35.0],
                    "Revenue": [105.0, 202.0, 298.0, 148.0, 252.0, 349.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            prep = self.preparer.apply_cleaning_plan(session.session_id, CleaningPlanSpec())
            v1 = prep.version_record

            b3_real = desc_engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(selected_variables=["Sector", "RD_Spend", "Revenue"], include_charts=True),
            )
            b4_real = self.analysis_engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="ols_multiple_regression",
                            parameters={
                                "dependent_variable": "Revenue",
                                "independent_variables": ["RD_Spend"],
                            },
                        ),
                    ],
                    alpha=0.05,
                ),
            )

            # 1. Reject out-of-bounds p-value before export
            corrupted_b4 = b4_real.model_dump()
            corrupted_b4["results"][0]["summary_metrics"]["p_value"] = 1.42
            with self.assertRaises(ValueError):
                self.exporter.export_research_report(
                    session_id=session.session_id,
                    request=ReportExportRequest(
                        report_title="Invalid P-Value Guardrail Test",
                        formats=["json"],
                    ),
                    descriptive_results=b3_real,
                    inferential_results=corrupted_b4,
                )

            # 2. Verify full cross-format fidelity across md, html, docx, and json
            resp = self.exporter.export_research_report(
                session_id=session.session_id,
                request=ReportExportRequest(
                    report_title="Cross-Format Fidelity Audit",
                    author_name="Empirical Quality Gate",
                    formats=["markdown", "html", "docx", "json"],
                ),
                descriptive_results=b3_real,
                inferential_results=b4_real,
            )
            art_map = {a.format: a for a in resp.artifacts}

            md_text = (PROJECT_ROOT / art_map["markdown"].relative_path).read_text(encoding="utf-8")
            html_text = (PROJECT_ROOT / art_map["html"].relative_path).read_text(encoding="utf-8")
            manifest = json.loads((PROJECT_ROOT / art_map["json"].relative_path).read_text(encoding="utf-8"))

            parsed_doc = Document(str((PROJECT_ROOT / art_map["docx"].relative_path).resolve()))
            docx_all_text = "\n".join(
                [p.text for p in parsed_doc.paragraphs]
                + [cell.text for tbl in parsed_doc.tables for row in tbl.rows for cell in row.cells]
            )

            headline = b4_real.results[0].headline_finding
            for artifact_text in (md_text, html_text, docx_all_text):
                self.assertIn("RD_Spend", artifact_text)
                self.assertIn("Revenue", artifact_text)
                self.assertIn("Sector", artifact_text)
                self.assertIn("ols_multiple_regression", artifact_text)
                self.assertIn(headline, artifact_text)

            self.assertEqual(manifest["provenance"]["active_version_id"], v1.version_id)
            self.assertEqual(len(manifest["inferential_analysis"]["results"]), 1)


    def test_08_reproducibility_recipe_and_cold_bundle_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "replay_source.csv"
            pd.DataFrame(
                {
                    "Advertising": [5.0, 10.0, 15.0, 20.0, 25.0, 30.0],
                    "Sales": [52.0, 99.0, 151.0, 203.0, 248.0, 302.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            prep = self.preparer.apply_cleaning_plan(session.session_id, CleaningPlanSpec())
            v1 = prep.version_record

            b4_resp = self.analysis_engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="correlation_analysis",
                            parameters={"variables": ["Advertising", "Sales"]},
                        ),
                    ],
                    alpha=0.05,
                ),
            )

            export_resp = self.exporter.export_research_report(
                session_id=session.session_id,
                request=ReportExportRequest(
                    report_title="Cold Bundle Replay Verification",
                    author_name="Reproducibility Auditor",
                    formats=["json", "zip"],
                    include_dataset_snapshot_in_zip=True,
                ),
                inferential_results=b4_resp,
            )
            art_map = {a.format: a for a in export_resp.artifacts}
            zip_abs = (PROJECT_ROOT / art_map["zip"].relative_path).resolve()

            # 1. Verify full cold replay from ZIP bundle alone
            replay_summary = ReproducibleReportExporter.verify_and_replay_bundle(zip_abs)
            self.assertTrue(replay_summary["bundle_verified"])
            self.assertTrue(replay_summary["dataset_snapshot_verified"])
            self.assertEqual(replay_summary["replayed_methods_count"], 1)
            self.assertEqual(replay_summary["recipe_schema_version"], "1.2.0")

            # 2. Tamper with bundled CSV inside a copied ZIP and confirm rejection
            tampered_zip = Path(tmpdir) / "tampered_bundle.zip"
            csv_member_name = f"dataset_{v1.version_id}.csv"
            with zipfile.ZipFile(zip_abs, "r") as zin, zipfile.ZipFile(tampered_zip, "w") as zout:
                for info in zin.infolist():
                    raw = zin.read(info.filename)
                    if info.filename == csv_member_name:
                        raw = raw + b"999.0,999.0\n"
                    zout.writestr(info, raw)

            with self.assertRaises(ValueError):
                ReproducibleReportExporter.verify_and_replay_bundle(tampered_zip)


if __name__ == "__main__":
    unittest.main(verbosity=2)
