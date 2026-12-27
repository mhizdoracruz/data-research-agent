"""
PHASE B4.1 FOCUSED TEST MODULE 4: REGRESSION RANK DEFICIENCY, CONSTANT PREDICTORS & MULTICOLLINEARITY
(api/test_b4_regression.py)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from api.discovery_explorer import InteractiveDatasetExplorer
from api.method_recommender import (
    MethodExecutionSpec,
    StatisticalExecutionRequest,
    UserControlledAnalysisEngine,
)


class TestB4RegressionDiagnostics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = UserControlledAnalysisEngine(explorer=cls.explorer)

    def test_01_rejects_constant_predictor_and_exact_collinearity(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_reg_rank.csv"
            n = 16
            x1 = np.linspace(1.0, 16.0, n)
            pd.DataFrame(
                {
                    "Y": 3.0 * x1 + np.sin(x1),
                    "X1": x1,
                    "X2_ExactDuplicate": x1 * 2.0,
                    "X3_Constant": [5.0] * n,
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            with self.assertRaises(ValueError):
                self.engine.execute_selected_methods(
                    session.session_id,
                    StatisticalExecutionRequest(
                        selected_methods=[
                            MethodExecutionSpec(
                                method_id="ols_multiple_regression",
                                parameters={
                                    "dependent_variable": "Y",
                                    "independent_variables": ["X1", "X3_Constant"],
                                },
                            )
                        ]
                    ),
                )

            with self.assertRaises(ValueError):
                self.engine.execute_selected_methods(
                    session.session_id,
                    StatisticalExecutionRequest(
                        selected_methods=[
                            MethodExecutionSpec(
                                method_id="ols_multiple_regression",
                                parameters={
                                    "dependent_variable": "Y",
                                    "independent_variables": ["X1", "X2_ExactDuplicate"],
                                },
                            )
                        ]
                    ),
                )

    def test_02_warns_on_high_vif_and_reports_coerced_or_dropped_rows(self):
        rng = np.random.default_rng(7)
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_reg_vif.csv"
            n = 20
            x1 = np.linspace(1.0, 20.0, n)
            x2 = x1 + rng.normal(0.0, 0.05, n)
            y = 2.0 * x1 + 1.5 * x2 + rng.normal(0.0, 0.5, n)
            df = pd.DataFrame({"Y": y, "X1": x1, "X2": x2})
            df.loc[0, "Y"] = np.nan
            df.to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="ols_multiple_regression",
                            parameters={
                                "dependent_variable": "Y",
                                "independent_variables": ["X1", "X2"],
                            },
                        )
                    ]
                ),
            )
            r0 = res.results[0]
            self.assertEqual(r0.sample_size_used, 19)
            self.assertEqual(r0.summary_metrics["dropped_incomplete_rows"], 1)
            self.assertTrue(any("VIF" in w for w in r0.assumption_warnings))


if __name__ == "__main__":
    unittest.main(verbosity=2)