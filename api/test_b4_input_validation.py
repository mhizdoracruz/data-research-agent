"""
PHASE B4.1 FOCUSED TEST MODULE 2: STRICT INPUT, TYPE & DUPLICATE-SELECTION VALIDATION
(api/test_b4_input_validation.py)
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


class TestB4InputValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = UserControlledAnalysisEngine(explorer=cls.explorer)

    def test_01_rejects_duplicate_self_paired_and_non_numeric_columns(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_validation.csv"
            pd.DataFrame(
                {
                    "Year": [2018, 2019, 2020, 2021, 2022, 2023],
                    "NumericA": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0],
                    "NumericB": [5.0, 15.0, 25.0, 35.0, 45.0, 55.0],
                    "TextOnly": ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"],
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
                                    "dependent_variable": "NumericA",
                                    "independent_variables": ["NumericB", "NumericB"],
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
                                    "dependent_variable": "NumericA",
                                    "independent_variables": ["NumericA", "NumericB"],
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
                                method_id="time_series_trend_and_breaks",
                                parameters={"time_column": "Year", "target_column": "TextOnly"},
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
                                method_id="categorical_association",
                                parameters={"row_variable": "TextOnly", "col_variable": "TextOnly"},
                            )
                        ]
                    ),
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)