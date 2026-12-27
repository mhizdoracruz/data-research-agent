"""
PHASE B3 FOCUSED TEST MODULE 5: B2 IMMUTABLE VERSION INTEGRATION & SHA-256 INTEGRITY
(api/test_b3_version_integrity.py)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from api.data_preparation import CleaningPlanSpec, InteractiveDataPreparer, MissingValueRule
from api.descriptive_stats import DescriptiveAnalysisRequest, DescriptiveStatsEngine
from api.discovery_explorer import InteractiveDatasetExplorer
from api.warehouses import IntegrityVerifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestB3VersionIntegrityAndValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.preparer = InteractiveDataPreparer(explorer=cls.explorer)
        cls.engine = DescriptiveStatsEngine(explorer=cls.explorer)

    def test_01_b3_reads_active_b2_version_verifies_sha256_and_never_mutates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "versioned_source.csv"
            pd.DataFrame(
                {
                    "Year": [2020, 2021, 2022, 2023],
                    "Value": [10.0, None, 30.0, 40.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            prep = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(
                    missing_rules=[MissingValueRule(column="Value", strategy="impute_mean")]
                ),
            )
            v2 = prep.version_record
            v2_abs = PROJECT_ROOT / v2.table_path
            v2_bytes_before = v2_abs.read_bytes()

            res = self.engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(include_charts=False),
            )

            # Verify provenance points to B2 version v2 and SHA-256 matches
            self.assertEqual(res.provenance.dataset_version_id, v2.version_id)
            self.assertEqual(res.provenance.dataset_sha256, v2.sha256_checksum)
            self.assertTrue(res.provenance.sha256_verified)
            self.assertEqual(v2_abs.read_bytes(), v2_bytes_before)
            self.assertTrue(IntegrityVerifier.verify_file_checksum(v2_abs, v2.sha256_checksum))

    def test_02_tampered_version_file_rejected_before_analysis(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "tamper_check.csv"
            pd.DataFrame(
                {
                    "Year": [2021, 2022, 2023],
                    "Metric": [100.0, 200.0, 300.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            session, base_ver = self.preparer._ensure_baseline_version(session)
            ver_abs = PROJECT_ROOT / base_ver.table_path

            # Tamper with the CSV bytes on disk
            ver_abs.write_text("Year,Metric\n2021,999999.0\n2022,200.0\n2023,300.0\n", encoding="utf-8")

            with self.assertRaises(ValueError):
                self.engine.analyze_session(session.session_id)

    def test_03_unknown_selected_variables_rejected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "invalid_select.csv"
            pd.DataFrame({"A": [1, 2], "B": [3, 4]}).to_csv(csv_path, index=False)
            session = self.explorer.create_session_from_local_file(csv_path)

            with self.assertRaises(ValueError):
                self.engine.analyze_session(
                    session.session_id,
                    DescriptiveAnalysisRequest(selected_variables=["A", "NonExistentCol"]),
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)