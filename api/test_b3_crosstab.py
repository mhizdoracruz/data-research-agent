"""
PHASE B3 FOCUSED TEST MODULE 2: CATEGORICAL FREQUENCIES & TWO-WAY CROSS-TABULATIONS
(api/test_b3_crosstab.py)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from api.descriptive_stats import (
    CrossTabRequest,
    DescriptiveAnalysisRequest,
    DescriptiveStatsEngine,
)
from api.discovery_explorer import InteractiveDatasetExplorer


class TestB3CrossTabAndFrequencies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = DescriptiveStatsEngine(explorer=cls.explorer)

    def test_01_frequency_cumulative_pct_and_crosstab_modes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "crosstab_data.csv"
            pd.DataFrame(
                {
                    "Region": ["North", "North", "North", "South", "South", "East"],
                    "Outcome": ["Pass", "Pass", "Fail", "Pass", "Fail", "Pass"],
                    "Score": [80.0, 90.0, 50.0, 85.0, 45.0, 75.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            # 1. Frequency table & row-normalized cross-tabulation
            res_pct = self.engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(
                    crosstab=CrossTabRequest(
                        row_variable="Region",
                        col_variable="Outcome",
                        normalize="index",
                    ),
                    include_charts=False,
                ),
            )
            freq_region = next(f for f in res_pct.frequency_tables if f.column == "Region")
            self.assertEqual(freq_region.mode_value, "North")
            self.assertEqual(freq_region.rows[-1].cumulative_pct, 100.0)

            self.assertIsNotNone(res_pct.crosstab)
            north_row = next(r for r in res_pct.crosstab.rows if r["Region"] == "North")
            self.assertAlmostEqual(north_row["Pass"], 66.67, places=2)
            self.assertAlmostEqual(north_row["Fail"], 33.33, places=2)

            # 2. Numeric mean cross-tabulation
            res_mean = self.engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(
                    crosstab=CrossTabRequest(
                        row_variable="Region",
                        col_variable="Outcome",
                        value_variable="Score",
                        agg_func="mean",
                    ),
                    include_charts=False,
                ),
            )
            north_mean = next(r for r in res_mean.crosstab.rows if r["Region"] == "North")
            self.assertAlmostEqual(north_mean["Pass"], 85.0, places=2)
            self.assertAlmostEqual(north_mean["Fail"], 50.0, places=2)

    def test_02_invalid_crosstab_combinations_rejected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "crosstab_invalid.csv"
            pd.DataFrame(
                {
                    "Region": ["North", "South"],
                    "Outcome": ["Pass", "Fail"],
                    "Score": [80.0, 70.0],
                }
            ).to_csv(csv_path, index=False)
            session = self.explorer.create_session_from_local_file(csv_path)

            # Combining normalize != 'none' with numeric value_variable must raise ValueError
            with self.assertRaises(ValueError):
                self.engine.analyze_session(
                    session.session_id,
                    DescriptiveAnalysisRequest(
                        crosstab=CrossTabRequest(
                            row_variable="Region",
                            col_variable="Outcome",
                            value_variable="Score",
                            agg_func="mean",
                            normalize="index",
                        )
                    ),
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)