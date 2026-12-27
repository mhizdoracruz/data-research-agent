"""
DEDICATED REGRESSION SUITE FOR C01–C10 & STAGE A (api/test_warehouses.py)
"""

import unittest
from pathlib import Path

from api.warehouses import (
    GeographyResolver,
    IntegrityVerifier,
    MultiWarehouseConnector,
    ResearchRequirements,
    SourceClassificationRegistry,
    WarehouseDatasetOption,
    WarehouseProvider,
    WorldBankDynamicProvider,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class _CrashingDummyProvider(WarehouseProvider):
    """Used to test C01: provider exception isolation."""

    provider_key = "crashing_dummy"
    warehouse_name = "Crashing Test Warehouse"

    def search(self, req: ResearchRequirements, geography, limit: int = 4):
        raise RuntimeError("Simulated unexpected provider crash")

    def fetch_raw_bytes(self, option: WarehouseDatasetOption):
        raise RuntimeError("Simulated download crash")


class TestStageACriticalFixes(unittest.TestCase):
    def test_01_geography_edge_cases(self):
        self.assertEqual(GeographyResolver.resolve("Child mortality in Kenya").status, "explicit_location")
        self.assertEqual(GeographyResolver.resolve("Global solar capacity trends").status, "global_scope")
        self.assertEqual(GeographyResolver.resolve("Literacy in Sub-Saharan Africa").iso3, "SSF")
        self.assertTrue(GeographyResolver.resolve("Rainfall trends").clarification_needed)
        amb = GeographyResolver.resolve("Agricultural output in Georgia")
        self.assertEqual(amb.status, "ambiguous")
        self.assertTrue(amb.clarification_needed)

    def test_02_duplicate_provider_registration_blocked(self):
        conn = MultiWarehouseConnector()
        with self.assertRaises(ValueError):
            conn.register_provider(WorldBankDynamicProvider())

    def test_c01_provider_exception_isolation(self):
        conn = MultiWarehouseConnector(providers=[_CrashingDummyProvider(), WorldBankDynamicProvider()])
        resp = conn.discover("Child mortality in Kenya")
        failed_diags = [d for d in resp.provider_diagnostics if d.provider_key == "crashing_dummy"]
        self.assertEqual(len(failed_diags), 1)
        self.assertEqual(failed_diags[0].status, "failed")
        self.assertGreater(len(resp.ranked_candidates), 0)

    def test_c02_no_silent_world_bank_global_fallback(self):
        conn = MultiWarehouseConnector(providers=[WorldBankDynamicProvider()])
        resp = conn.discover("Child mortality and immunization trends")
        self.assertEqual(resp.geography.status, "unspecified")
        self.assertEqual(len(resp.ranked_candidates), 0)
        self.assertTrue(any(e.error_category == "location_required" for e in resp.provider_errors))

    def test_c05_c06_strict_qualification_and_honest_licensing(self):
        _, qual_li, _, _, _, _, _, log_li = SourceClassificationRegistry.evaluate(
            "https://www.linkedin.com/pulse/ghana-inflation-trends", "Ghana Inflation", "Market commentary"
        )
        self.assertEqual(qual_li, "rejected_non_dataset")
        self.assertEqual(log_li.decision, "rejected")

        _, qual, _, _, _, _, _, log = SourceClassificationRegistry.evaluate(
            "https://example-news.org/blog/health-statistics-overview",
            "Health Statistics Overview",
            "An article discussing general statistics.",
        )
        self.assertEqual(qual, "rejected_non_dataset")
        self.assertEqual(log.decision, "rejected")

        _, qual_wb, _, _, lic_verif, _, _, _ = SourceClassificationRegistry.evaluate(
            "https://data.worldbank.org/indicator/SH.DYN.MORT",
            "Mortality rate indicator",
            "World Bank indicator dataset",
        )
        self.assertEqual(qual_wb, "verified_repository_endpoint")
        self.assertEqual(lic_verif, "domain_policy_inferred")

    def test_c07_c08_c10_structured_failure_and_honest_statuses(self):
        conn = MultiWarehouseConnector()
        bad_opt = WarehouseDatasetOption(
            candidate_id="institutional_web:bad123",
            provider_key="institutional_web",
            warehouse_name="Broken Portal",
            source_classification="open_dataset_repository",
            qualification="direct_tabular_file",
            publisher="Broken Portal",
            license_info="Unknown",
            license_verification="unverified_check_source",
            title="Nonexistent CSV",
            detected_format="csv",
            format_support="tabular_supported",
            source_url="https://127.0.0.1:1/nonexistent.csv",
        )
        failed_art = conn.fetch_and_verify(bad_opt)
        self.assertEqual(failed_art.retrieval_status, "retrieval_failed")
        self.assertEqual(failed_art.checksum_status, "not_applicable_failed_retrieval")
        self.assertEqual(failed_art.source_identity_status, "unverified_failed_retrieval")
        self.assertIsNotNone(failed_art.failure_reason)

    def test_c03_c04_c09_live_world_bank_and_honest_metrics(self):
        conn = MultiWarehouseConnector(providers=[WorldBankDynamicProvider()])
        resp = conn.discover("Child mortality in Kenya")
        self.assertGreater(len(resp.ranked_candidates), 0)
        top = resp.ranked_candidates[0]
        self.assertGreater(top.verified_observation_count or 0, 20)
        self.assertGreater(resp.top5_mean_heuristic_score, 0.0)

        art = conn.fetch_and_verify(top)
        self.assertEqual(art.retrieval_status, "retrieved_ok")
        self.assertEqual(art.checksum_status, "sha256_verified_match")
        self.assertEqual(art.source_identity_status, "tls_official_api_host")
        self.assertEqual(art.data_validation_status, "validated_tabular_structure")
        self.assertTrue(IntegrityVerifier.verify_file_checksum(PROJECT_ROOT / art.raw_bytes_path, art.sha256_checksum))


if __name__ == "__main__":
    unittest.main(verbosity=2)