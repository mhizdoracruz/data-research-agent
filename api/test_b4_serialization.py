"""
PHASE B4.1 FOCUSED TEST MODULE 7: FULL-RESPONSE STRICT JSON SERIALIZATION (ALLOW_NAN=FALSE)
(api/test_b4_serialization.py)
"""

from __future__ import annotations

import json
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


class TestB4StrictJsonSerialization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = UserControlledAnalysisEngine(explorer=cls.explorer)

    def test_01_full_statistical_response_serializes_with_allow_nan_false(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_json_safety.csv"
            pd.DataFrame(
                {
                    "Year": [2015, 2016, 2017, 2018, 2019, 2020],
                    "FlatMetric": [42.0, 42.0, 42.0, 42.0, 42.0, 42.0],
                    "SparseMetric": [1.0, 2.0, None, None, None, None],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="time_series_trend_and_breaks",
                            parameters={"time_column": "Year", "target_column": "FlatMetric"},
                        ),
                        MethodExecutionSpec(
                            method_id="correlation_analysis",
                            parameters={"variables": ["FlatMetric", "SparseMetric"]},
                        ),
                    ]
                ),
            )

            raw_json = json.dumps(res.model_dump(), allow_nan=False)
            parsed = json.loads(raw_json)
            self.assertEqual(parsed["session_id"], session.session_id)
            self.assertEqual(len(parsed["results"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)