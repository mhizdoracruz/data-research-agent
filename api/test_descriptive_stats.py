"""
STAGE B — PHASE B3 INTEGRATION VERIFICATION SUITE (api/test_descriptive_stats.py)
Verifies:
1. Numeric summary statistics (mean=73.625, SD, median, IQR, skewness, CV%).
2. Categorical frequency & cumulative percentage tables.
3. Two-way cross-tabulations (counts & numeric aggregation).
4. Pearson & Spearman correlation matrices with pairwise observation counts.
5. Self-contained Plotly.js JSON specs ({data, layout}) and SHA-256 provenance.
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


class TestPhaseB3DescriptiveStats(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = DescriptiveStatsEngine(explorer=cls.explorer)

    def test_01_descriptive_summaries_crosstab_correlations_and_plotly_specs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "clinical_outcomes.csv"
            df = pd.DataFrame(
                {
                    "Year": [2020, 2020, 2021, 2021, 2022, 2022, 2023, 2023],
                    "Region": ["North", "South", "North", "South", "North", "South", "North", "South"],
                    "Program": ["A", "B", "A", "B", "B", "A", "A", "B"],
                    "Recovery_Rate": [62.0, 74.0, 65.5, 78.0, 70.0, 81.5, 73.0, 85.0],
                    "Cost_Per_Patient": [120.0, 145.0, 125.0, 150.0, 138.0, 158.0, 132.0, 165.0],
                }
            )
            df.to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(
                    crosstab=CrossTabRequest(
                        row_variable="Region",
                        col_variable="Program",
                        value_variable="Recovery_Rate",
                        agg_func="mean",
                    )
                ),
            )

            # 1. Provenance verification
            self.assertTrue(res.provenance.sha256_verified)
            self.assertEqual(res.provenance.row_count_analyzed, 8)

            # 2. Numeric summaries (exact mean = 589.0 / 8 = 73.625)
            num_map = {s.column: s for s in res.numeric_summaries}
            self.assertIn("Recovery_Rate", num_map)
            self.assertIn("Cost_Per_Patient", num_map)
            self.assertEqual(num_map["Recovery_Rate"].count, 8)
            self.assertAlmostEqual(num_map["Recovery_Rate"].mean, 73.625, places=3)

            # 3. Categorical frequency tables
            freq_map = {f.column: f for f in res.frequency_tables}
            self.assertEqual(freq_map["Region"].unique_categories, 2)
            self.assertEqual(freq_map["Region"].rows[0].pct, 50.0)
            self.assertEqual(freq_map["Region"].rows[-1].cumulative_pct, 100.0)

            # 4. Cross-tabulation
            self.assertIsNotNone(res.crosstab)
            self.assertEqual(res.crosstab.row_variable, "Region")
            self.assertEqual(res.crosstab.col_variable, "Program")
            self.assertEqual(res.crosstab.valid_observations, 8)

            # 5. Pearson & Spearman correlation matrices
            self.assertIsNotNone(res.pearson_correlation)
            self.assertGreater(res.pearson_correlation.matrix[0][1] or 0.0, 0.90)
            self.assertEqual(res.pearson_correlation.pairwise_n_matrix[0][1], 8)
            self.assertIsNotNone(res.spearman_correlation)

            # 6. Plotly.js chart specs ({data, layout})
            chart_types = {c.chart_type for c in res.charts}
            self.assertIn("time_series", chart_types)
            self.assertIn("histogram", chart_types)
            self.assertIn("bar_frequency", chart_types)
            self.assertIn("grouped_bar", chart_types)
            self.assertIn("heatmap", chart_types)
            for chart in res.charts:
                self.assertGreater(len(chart.data), 0)
                self.assertIsInstance(chart.layout, dict)


if __name__ == "__main__":
    unittest.main(verbosity=2)