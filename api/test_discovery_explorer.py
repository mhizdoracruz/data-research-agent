"""
STAGE B — PHASE B1 VERIFICATION SUITE (api/test_discovery_explorer.py)
Verifies:
1. Local CSV upload profiling, SHA-256 provenance, TanStack Table pagination, and reversible user selection.
2. Local Excel upload unified DatasetSession contract.
3. Live warehouse discovery -> DatasetSession initialization.
4. Session persistence and recovery across fresh InteractiveDatasetExplorer instances (simulated restart).
5. Multiple warehouse datasets merged into one session while preserving each dataset's individual provenance.
6. Duplicate column names normalized cleanly & unsupported file formats rejected.
7. Empty datasets and columns containing 100% missing values handled safely.
8. Invalid column selections and nonexistent category filters handled safely.
9. Date/Year filtering with missing or invalid dates without crashing.
10. Confirmation that user selections & transformations never overwrite original raw bytes or base_table_path.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from api.discovery_explorer import (
    InteractiveDatasetExplorer,
    UserSelectionSpec,
)
from api.warehouses import IntegrityVerifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestPhaseB1DiscoveryExplorer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()

    def test_01_local_csv_upload_profiling_and_user_selection(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "regional_health_survey.csv"
            df = pd.DataFrame(
                {
                    "Year": [2019, 2020, 2021, 2022, 2023, 2024, 2024],
                    "Region": ["North", "North", "South", "South", "East", "East", "West"],
                    "Mortality_Rate": [68.2, 65.4, 52.1, 49.8, 58.0, None, 210.5],
                    "Clinic_Visits": [120, 135, 210, 225, 180, 195, 160],
                }
            )
            df.to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(
                file_path=csv_path,
                dataset_title="Regional Health Survey",
            )

            self.assertEqual(session.source_mode, "local_upload")
            self.assertEqual(len(session.provenance_artifacts), 1)
            art = session.provenance_artifacts[0]
            self.assertEqual(art.checksum_status, "sha256_verified_match")
            self.assertTrue(
                IntegrityVerifier.verify_file_checksum(
                    PROJECT_ROOT / art.raw_bytes_path, art.sha256_checksum
                )
            )

            profiles_by_name = {p.name: p for p in session.variable_profiles}
            self.assertEqual(profiles_by_name["Year"].semantic_role, "temporal")
            self.assertEqual(profiles_by_name["Region"].semantic_role, "categorical")
            self.assertEqual(profiles_by_name["Mortality_Rate"].semantic_role, "numeric_continuous")
            self.assertEqual(profiles_by_name["Mortality_Rate"].missing_count, 1)
            self.assertGreaterEqual(profiles_by_name["Mortality_Rate"].iqr_outlier_count or 0, 1)

            region_cats = {c.value: c.count for c in profiles_by_name["Region"].top_categories}
            self.assertEqual(region_cats["North"], 2)
            self.assertEqual(region_cats["South"], 2)

            page1 = self.explorer.get_preview_page(session.session_id, offset=0, limit=4)
            self.assertEqual(page1.total_rows, 7)
            self.assertEqual(len(page1.rows), 4)
            page2 = self.explorer.get_preview_page(session.session_id, offset=4, limit=4)
            self.assertEqual(len(page2.rows), 3)
            self.assertIsNone(page2.rows[1]["Mortality_Rate"])

            filtered_session = self.explorer.apply_user_selection(
                session.session_id,
                UserSelectionSpec(
                    selected_columns=["Year", "Region", "Mortality_Rate"],
                    category_filters={"Region": ["North", "South"]},
                    min_year=2020,
                    max_year=2023,
                ),
            )
            self.assertEqual(filtered_session.row_count, 3)
            self.assertEqual(filtered_session.column_count, 3)
            self.assertNotIn("Clinic_Visits", [p.name for p in filtered_session.variable_profiles])

            restored_session = self.explorer.apply_user_selection(
                session.session_id,
                UserSelectionSpec(
                    selected_columns=["Year", "Region", "Mortality_Rate", "Clinic_Visits"]
                ),
            )
            self.assertEqual(restored_session.row_count, 7)
            self.assertEqual(restored_session.column_count, 4)

    def test_02_local_excel_upload_unified_contract(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            xlsx_path = Path(tmpdir) / "port_cargo.xlsx"
            df = pd.DataFrame(
                {
                    "Year": [2020, 2021, 2022, 2023],
                    "Port": ["Apapa", "Onne", "Apapa", "Onne"],
                    "TEU_Volume": [950000.0, 410000.0, 1020000.0, 455000.0],
                }
            )
            df.to_excel(xlsx_path, index=False)

            session = self.explorer.create_session_from_local_file(xlsx_path)
            self.assertEqual(session.source_mode, "local_upload")
            self.assertEqual(session.row_count, 4)
            self.assertEqual(session.provenance_artifacts[0].original_format, "excel")

    def test_03_live_warehouse_discovery_to_exploration_session(self):
        discovery = self.explorer.discover_sources("Child mortality in Kenya")
        self.assertGreater(len(discovery.ranked_candidates), 0)
        top_opt = discovery.ranked_candidates[0]

        session = self.explorer.create_session_from_warehouse([top_opt])
        self.assertEqual(session.source_mode, "warehouse_single")
        self.assertGreater(session.row_count, 20)
        self.assertEqual(
            session.provenance_artifacts[0].checksum_status,
            "sha256_verified_match",
        )

    def test_04_session_persistence_and_recovery_after_restart(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "restart_check.csv"
            pd.DataFrame(
                {
                    "Year": [2021, 2022, 2023],
                    "Metric": [10.5, 20.5, 30.5],
                }
            ).to_csv(csv_path, index=False)

            created = self.explorer.create_session_from_local_file(
                file_path=csv_path,
                dataset_title="Persistence Check Dataset",
            )
            session_id = created.session_id

            # Instantiate a brand-new explorer to simulate a full application restart
            restarted_explorer = InteractiveDatasetExplorer()
            recovered = restarted_explorer.load_session(session_id)

            self.assertEqual(recovered.session_id, session_id)
            self.assertEqual(recovered.dataset_title, "Persistence Check Dataset")
            self.assertEqual(recovered.row_count, 3)
            self.assertEqual(len(recovered.provenance_artifacts), 1)

            preview = restarted_explorer.get_preview_page(session_id, offset=0, limit=10)
            self.assertEqual(len(preview.rows), 3)

            with self.assertRaises(FileNotFoundError):
                restarted_explorer.load_session("sess_nonexistent_99999")

    def test_05_multiple_warehouse_datasets_and_individual_provenance(self):
        disc_mort = self.explorer.discover_sources("Under-5 mortality rate in Kenya")
        disc_meas = self.explorer.discover_sources("Measles immunization in Kenya")
        self.assertGreater(len(disc_mort.ranked_candidates), 0)
        self.assertGreater(len(disc_meas.ranked_candidates), 0)

        opt_1 = disc_mort.ranked_candidates[0]
        opt_2 = next(
            (c for c in disc_meas.ranked_candidates if c.candidate_id != opt_1.candidate_id),
            disc_meas.ranked_candidates[0],
        )

        merged_session = self.explorer.create_session_from_warehouse([opt_1, opt_2])
        self.assertEqual(merged_session.source_mode, "warehouse_merged")
        self.assertEqual(len(merged_session.provenance_artifacts), 2)

        # Verify each artifact retains its own independent SHA-256 checksum, URL, and raw file
        art_1, art_2 = merged_session.provenance_artifacts
        self.assertNotEqual(art_1.dataset_id, art_2.dataset_id)
        self.assertNotEqual(art_1.sha256_checksum, art_2.sha256_checksum)
        self.assertEqual(art_1.checksum_status, "sha256_verified_match")
        self.assertEqual(art_2.checksum_status, "sha256_verified_match")
        self.assertTrue(
            IntegrityVerifier.verify_file_checksum(PROJECT_ROOT / art_1.raw_bytes_path, art_1.sha256_checksum)
        )
        self.assertTrue(
            IntegrityVerifier.verify_file_checksum(PROJECT_ROOT / art_2.raw_bytes_path, art_2.sha256_checksum)
        )

    def test_06_duplicate_column_names_and_unsupported_file_formats(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Duplicate headers in raw CSV
            dup_csv = Path(tmpdir) / "dup_headers.csv"
            dup_csv.write_text(
                "Year,Revenue,Revenue,Revenue\n2021,100,110,120\n2022,130,140,150\n",
                encoding="utf-8",
            )
            session = self.explorer.create_session_from_local_file(dup_csv)
            col_names = [p.name for p in session.variable_profiles]
            self.assertEqual(col_names, ["Year", "Revenue", "Revenue_2", "Revenue_3"])
            self.assertTrue(any(t.step == "deduplicate_column_headers" for t in session.transformations))

            # Unsupported file formats (.txt, .pdf, .parquet) must be rejected cleanly
            bad_txt = Path(tmpdir) / "notes.txt"
            bad_txt.write_text("Not a tabular dataset", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.explorer.create_session_from_local_file(bad_txt)

            bad_pdf = Path(tmpdir) / "report.pdf"
            bad_pdf.write_bytes(b"%PDF-1.4 fake pdf")
            with self.assertRaises(ValueError):
                self.explorer.create_session_from_local_file(bad_pdf)

    def test_07_empty_datasets_and_all_missing_columns(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. Header-only empty dataset must be rejected
            empty_csv = Path(tmpdir) / "empty_rows.csv"
            empty_csv.write_text("Year,Region,Value\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.explorer.create_session_from_local_file(empty_csv)

            # 2. Dataset containing an all-NaN column must profile safely without crashing
            all_null_csv = Path(tmpdir) / "all_null_col.csv"
            pd.DataFrame(
                {
                    "Year": [2020, 2021, 2022],
                    "Valid_Metric": [12.0, 14.5, 16.0],
                    "Empty_Metric": [None, None, None],
                }
            ).to_csv(all_null_csv, index=False)

            session = self.explorer.create_session_from_local_file(all_null_csv)
            profiles = {p.name: p for p in session.variable_profiles}
            self.assertEqual(profiles["Empty_Metric"].missing_count, 3)
            self.assertEqual(profiles["Empty_Metric"].missing_pct, 100.0)
            self.assertIsNone(profiles["Empty_Metric"].mean)

    def test_08_invalid_column_selections_and_nonexistent_category_filters(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "selection_edge.csv"
            pd.DataFrame(
                {
                    "Year": [2021, 2022, 2023],
                    "Sector": ["Agriculture", "Health", "Energy"],
                    "Output": [50.0, 60.0, 70.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            # Completely nonexistent column names -> ValueError
            with self.assertRaises(ValueError):
                self.explorer.apply_user_selection(
                    session.session_id,
                    UserSelectionSpec(selected_columns=["Ghost_Col_1", "Ghost_Col_2"]),
                )

            # Fewer than 2 valid columns -> ValueError
            with self.assertRaises(ValueError):
                self.explorer.apply_user_selection(
                    session.session_id,
                    UserSelectionSpec(selected_columns=["Output"]),
                )

            # Nonexistent category filter value yields 0 rows -> ValueError (working table preserved)
            with self.assertRaises(ValueError):
                self.explorer.apply_user_selection(
                    session.session_id,
                    UserSelectionSpec(
                        selected_columns=["Year", "Sector", "Output"],
                        category_filters={"Sector": ["NonExistentSectorXYZ"]},
                    ),
                )

            # Confirm failed selection did not corrupt the saved session
            reloaded = self.explorer.load_session(session.session_id)
            self.assertEqual(reloaded.row_count, 3)

    def test_09_date_filtering_with_missing_or_invalid_dates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "dirty_years.csv"
            pd.DataFrame(
                {
                    "Year": ["2019", "invalid_yr", None, "2021", "2023", "not_a_date"],
                    "Value": [10.0, 15.0, 20.0, 25.0, 30.0, 35.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            filtered = self.explorer.apply_user_selection(
                session.session_id,
                UserSelectionSpec(
                    selected_columns=["Year", "Value"],
                    min_year=2020,
                    max_year=2024,
                ),
            )
            # Only 2021 and 2023 satisfy [2020..2024]; invalid/null dates are safely excluded
            self.assertEqual(filtered.row_count, 2)

    def test_10_transformations_never_overwrite_original_dataset(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "immutable_source.csv"
            original_text = (
                "Year,Region,Score\n"
                "2020,North,45.0\n"
                "2021,South,55.0\n"
                "2022,East,65.0\n"
                "2023,West,75.0\n"
            )
            csv_path.write_text(original_text, encoding="utf-8")

            session = self.explorer.create_session_from_local_file(csv_path)
            art = session.provenance_artifacts[0]
            raw_abs = PROJECT_ROOT / art.raw_bytes_path
            base_abs = PROJECT_ROOT / session.base_table_path

            orig_raw_bytes = raw_abs.read_bytes()
            orig_base_bytes = base_abs.read_bytes()

            # Apply aggressive subsetting to working table
            narrowed = self.explorer.apply_user_selection(
                session.session_id,
                UserSelectionSpec(
                    selected_columns=["Year", "Score"],
                    category_filters={"Region": ["North"]},
                ),
            )
            self.assertEqual(narrowed.row_count, 1)
            self.assertEqual(narrowed.column_count, 2)

            # Confirm raw preserved file, base table, and SHA-256 checksum are 100% untouched
            self.assertEqual(raw_abs.read_bytes(), orig_raw_bytes)
            self.assertEqual(base_abs.read_bytes(), orig_base_bytes)
            self.assertTrue(IntegrityVerifier.verify_file_checksum(raw_abs, art.sha256_checksum))


if __name__ == "__main__":
    unittest.main(verbosity=2)