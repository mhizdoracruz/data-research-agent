"""
PHASE B4.1 FOCUSED TEST MODULE 5: WELCH'S ANOVA & SINGLETON GROUP REPORTING
(api/test_b4_group_comparison.py)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from api.discovery_explorer import InteractiveDatasetExplorer
from api.method_recommender import (
    MethodExecutionSpec,
    StatisticalExecutionRequest,
    UserControlledAnalysisEngine,
)


class TestB4GroupComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = UserControlledAnalysisEngine(explorer=cls.explorer)

    def test_01_welch_anova_triggered_on_heteroscedastic_groups_and_singleton_reported(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_groups.csv"
            pd.DataFrame(
                {
                    "Arm": (
                        ["LowVar"] * 6
                        + ["HighVar"] * 6
                        + ["MidVar"] * 6
                        + ["Isolated"]
                    ),
                    "Score": (
                        [50.0, 50.1, 49.9, 50.0, 50.2, 49.8]
                        + [20.0, 95.0, 15.0, 100.0, 25.0, 90.0]
                        + [65.0, 68.0, 62.0, 70.0, 64.0, 67.0]
                        + [88.0]
                    ),
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="group_comparison_parametric",
                            parameters={"group_variable": "Arm", "outcome_variable": "Score"},
                        ),
                        MethodExecutionSpec(
                            method_id="group_comparison_nonparametric",
                            parameters={"group_variable": "Arm", "outcome_variable": "Score"},
                        ),
                    ]
                ),
            )
            param_res, nonparam_res = res.results
            self.assertEqual(param_res.sample_size_used, 18)
            self.assertTrue(param_res.summary_metrics["unequal_variance_detected"])
            self.assertEqual(param_res.summary_metrics["test_used"], "Welch's Heteroscedastic One-Way ANOVA")
            self.assertEqual(param_res.summary_metrics["excluded_singleton_groups"], ["Isolated"])
            self.assertEqual(nonparam_res.summary_metrics["excluded_singleton_groups"], ["Isolated"])


if __name__ == "__main__":
    unittest.main(verbosity=2)