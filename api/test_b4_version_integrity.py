"""
PHASE B4.1 FOCUSED TEST MODULE 1: B2 IMMUTABLE ACTIVE-VERSION ENFORCEMENT & SHA-256 INTEGRITY
(api/test_b4_version_integrity.py)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from api.data_preparation import CleaningPlanSpec, InteractiveDataPreparer, MissingValueRule
from api.discovery_explorer import InteractiveDatasetExplorer
from api.method_recommender import (
    MethodExecutionSpec,
    StatisticalExecutionRequest,
    UserControlledAnalysisEngine,
)
from api.warehouses import IntegrityVerifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestB4VersionIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.preparer = InteractiveDataPreparer(explorer=cls.explorer)
        cls.engine = UserControlledAnalysisEngine(explorer=cls.explorer, preparer=cls.preparer)

    def test_01_enforces_b2_immutable_baseline_and_subsequent_versions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_v_enforce.csv"
            pd.DataFrame(
                {
                    "X": [1.0, 2.0, 3.0, 4.0, 5.0],
                    "Y": [2.0, 4.0, 6.0, 8.0, 10.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res_v1 = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(method_id="correlation_analysis", parameters={"variables": ["X", "Y"]})
                    ]
                ),
            )
            reloaded = self.explorer.load_session(session.session_id)
            self.assertGreaterEqual(len(reloaded.version_history), 1)
            self.assertNotEqual(res_v1.provenance.dataset_version_id, "unversioned_working")
            self.assertEqual(res_v1.provenance.dataset_version_id, reloaded.version_history[0].version_id)
            self.assertEqual(res_v1.provenance.dataset_version_id, reloaded.current_version_id)
            self.assertEqual(res_v1.provenance.dataset_table_path, reloaded.version_history[0].table_path)
            self.assertTrue(res_v1.provenance.sha256_verified)

            mutable_work = PROJECT_ROOT / reloaded.working_table_path
            mutable_work.write_text("X,Y\n1.0,9999.0\n2.0,4.0\n3.0,6.0\n4.0,8.0\n5.0,10.0\n", encoding="utf-8")

            res_still_v1 = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(method_id="correlation_analysis", parameters={"variables": ["X", "Y"]})
                    ]
                ),
            )
            self.assertAlmostEqual(res_still_v1.results[0].result_table[0]["Pearson_r"], 1.0, places=4)

    def test_02_tracks_b2_version_switch_and_rejects_checksum_tampering(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_v_tamper.csv"
            pd.DataFrame(
                {
                    "X": [1.0, 2.0, 3.0, 4.0, 5.0],
                    "Y": [10.0, None, 30.0, 40.0, 50.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            prep = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(missing_rules=[MissingValueRule(column="Y", strategy="impute_mean")]),
            )
            v2 = prep.version_record
            v2_abs = PROJECT_ROOT / v2.table_path
            self.assertTrue(IntegrityVerifier.verify_file_checksum(v2_abs, v2.sha256_checksum))

            v2_abs.write_text("X,Y\n1.0,0.0\n2.0,0.0\n3.0,0.0\n4.0,0.0\n5.0,0.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.engine.execute_selected_methods(
                    session.session_id,
                    StatisticalExecutionRequest(
                        selected_methods=[
                            MethodExecutionSpec(method_id="correlation_analysis", parameters={"variables": ["X", "Y"]})
                        ]
                    ),
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)