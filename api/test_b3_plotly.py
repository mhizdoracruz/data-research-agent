"""
PHASE B3 FOCUSED TEST MODULE 4: PLOTLY.JS SPECIFICATIONS, JSON SAFETY & LARGE-DATASET GUARDS
(api/test_b3_plotly.py)
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from api.descriptive_stats import DescriptiveAnalysisRequest, DescriptiveStatsEngine
from api.discovery_explorer import InteractiveDatasetExplorer


class TestB3PlotlyVisualizations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = DescriptiveStatsEngine(explorer=cls.explorer)

    def test_01_strict_json_serialization_and_large_dataset_downsampling(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "large_series.csv"
            n = 1200
            vals = np.linspace(10.0, 500.0, n)
            vals[::50] = np.nan  # Include NaNs to verify JSON allow_nan=False compliance
            pd.DataFrame(
                {
                    "Date": pd.date_range("2020-01-01", periods=n, freq="D").astype(str),
                    "Signal": vals,
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(include_charts=True, max_plot_points=200),
            )

            ts_chart = next(c for c in res.charts if c.chart_type == "time_series")
            self.assertTrue(ts_chart.downsampled)
            self.assertEqual(ts_chart.original_point_count, n)
            self.assertLessEqual(ts_chart.plotted_point_count or 9999, 200)

            # Verify strict RFC-compliant JSON serialization with allow_nan=False
            for chart in res.charts:
                serialized = json.dumps({"data": chart.data, "layout": chart.layout}, allow_nan=False)
                self.assertIsInstance(serialized, str)


if __name__ == "__main__":
    unittest.main(verbosity=2)