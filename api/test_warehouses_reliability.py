"""
v1.2 Warehouse Reliability & Live Provider Verification Suite.

- Runs deterministic retry, Retry-After rate-limit, multi-page series pagination,
  and provider health tests on every test run.
- Runs live network provider verification against World Bank & Open-Meteo APIs when
  RUN_LIVE_WAREHOUSE_TESTS=1 is set in the environment.
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import pandas as pd

from api.warehouses import (
    MultiWarehouseConnector,
    OpenMeteoArchiveProvider,
    WarehouseDatasetOption,
    WorldBankDynamicProvider,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _mock_response(
    url: str,
    status_code: int = 200,
    json_payload: object | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    req = httpx.Request("GET", url)
    content = json.dumps(json_payload).encode("utf-8") if json_payload is not None else b""
    hdrs = {"content-type": "application/json"}
    if headers:
        hdrs.update(headers)
    return httpx.Response(status_code=status_code, content=content, headers=hdrs, request=req)


def _artifact_row_count(artifact: object) -> int:
    for attr in ("row_count", "rows_parsed", "verified_row_count"):
        val = getattr(artifact, attr, None)
        if isinstance(val, int) and val > 0:
            return val
    rel_path = getattr(artifact, "processed_table_path", "")
    if rel_path:
        abs_path = (PROJECT_ROOT / rel_path).resolve()
        if abs_path.is_file():
            return len(pd.read_csv(abs_path))
    return 0


class TestWarehouseReliability(unittest.TestCase):
    def test_01_rate_limit_retry_after_and_503_backoff_recovery(self) -> None:
        provider = WorldBankDynamicProvider()
        url = "https://api.worldbank.org/v2/country/NGA/indicator/NY.GDP.MKTP.KD.ZG?format=json&per_page=1000"
        opt = WarehouseDatasetOption(
            candidate_id="world_bank_api:NY.GDP.MKTP.KD.ZG:NGA",
            provider_key="world_bank_api",
            warehouse_name=provider.warehouse_name,
            source_classification="official_api",
            qualification="direct_api_endpoint",
            publisher="World Bank",
            license_info="CC BY 4.0",
            license_verification="explicit_api_license",
            title="GDP Growth Nigeria",
            detected_format="json",
            format_support="structured_json_supported",
            source_url=url,
            metadata={"indicator_code": "NY.GDP.MKTP.KD.ZG", "iso3": "NGA"},
        )

        responses = [
            _mock_response(url, status_code=429, headers={"Retry-After": "0.05"}),
            _mock_response(url, status_code=503),
            _mock_response(
                url,
                status_code=200,
                json_payload=[
                    {"page": 1, "pages": 1, "per_page": 1000, "total": 2},
                    [
                        {"countryiso3code": "NGA", "date": "2022", "value": 3.25},
                        {"countryiso3code": "NGA", "date": "2023", "value": 2.86},
                    ],
                ],
            ),
        ]

        with patch("httpx.get", side_effect=responses) as mock_get, patch("time.sleep") as mock_sleep:
            raw_bytes, fname, fmt = provider.fetch_raw_bytes(opt)

        self.assertEqual(mock_get.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)
        self.assertEqual(fname, "worldbank_NY.GDP.MKTP.KD.ZG_NGA.json")
        self.assertEqual(fmt, "json")
        parsed = json.loads(raw_bytes.decode("utf-8"))
        self.assertEqual(len(parsed[1]), 2)

    def test_02_multipage_world_bank_series_merges_all_pages(self) -> None:
        connector = MultiWarehouseConnector()
        base_url = "https://api.worldbank.org/v2/country/WLD/indicator/FP.CPI.TOTL.ZG?format=json&per_page=2"
        opt = WarehouseDatasetOption(
            candidate_id="world_bank_api:FP.CPI.TOTL.ZG:WLD",
            provider_key="world_bank_api",
            warehouse_name="World Bank Open Data (Live Cross-Sector API)",
            source_classification="official_api",
            qualification="direct_api_endpoint",
            publisher="World Bank",
            license_info="CC BY 4.0",
            license_verification="explicit_api_license",
            title="Inflation CPI (Multi-Page)",
            detected_format="json",
            format_support="structured_json_supported",
            source_url=base_url,
            metadata={"indicator_code": "FP.CPI.TOTL.ZG", "iso3": "WLD"},
        )

        page_1 = _mock_response(
            base_url,
            status_code=200,
            json_payload=[
                {"page": 1, "pages": 2, "per_page": 2, "total": 3},
                [
                    {"countryiso3code": "WLD", "country": {"value": "World"}, "date": "2021", "value": 3.5},
                    {"countryiso3code": "WLD", "country": {"value": "World"}, "date": "2022", "value": 8.0},
                ],
            ],
        )
        page_2 = _mock_response(
            base_url + "&page=2",
            status_code=200,
            json_payload=[
                {"page": 2, "pages": 2, "per_page": 2, "total": 3},
                [
                    {"countryiso3code": "WLD", "country": {"value": "World"}, "date": "2023", "value": 5.7},
                ],
            ],
        )

        with patch("httpx.get", side_effect=[page_1, page_2]) as mock_get:
            artifact = connector.fetch_and_verify(opt)

        self.assertEqual(mock_get.call_count, 2)
        self.assertTrue(artifact.checksum_verified)
        self.assertEqual(_artifact_row_count(artifact), 3)

    def test_03_provider_health_diagnostics_offline(self) -> None:
        connector = MultiWarehouseConnector()
        health = connector.check_provider_health(probe_network=False)
        self.assertEqual(health["provider_count"], 3)
        keys = {p["provider_key"] for p in health["providers"]}
        self.assertEqual(keys, {"world_bank_api", "open_meteo_archive", "institutional_web"})


@unittest.skipUnless(
    os.getenv("RUN_LIVE_WAREHOUSE_TESTS") == "1",
    "Opt-in live network test: set RUN_LIVE_WAREHOUSE_TESTS=1 to verify live World Bank & Open-Meteo APIs.",
)
class TestLiveWarehouseProviders(unittest.TestCase):
    def test_live_01_world_bank_discovery_and_verified_ingestion(self) -> None:
        connector = MultiWarehouseConnector(providers=[WorldBankDynamicProvider()])
        discovery = connector.discover("GDP growth annual percent", country_iso3="NGA")
        candidates = discovery.ranked_candidates
        self.assertGreaterEqual(len(candidates), 1)
        artifact = connector.fetch_and_verify(candidates[0])
        self.assertTrue(artifact.checksum_verified)
        self.assertGreater(_artifact_row_count(artifact), 10)

    def test_live_02_open_meteo_era5_ingestion(self) -> None:
        connector = MultiWarehouseConnector(providers=[OpenMeteoArchiveProvider()])
        discovery = connector.discover("daily temperature and rainfall in Lagos 2023 to 2023")
        candidates = discovery.ranked_candidates
        self.assertEqual(len(candidates), 1)
        artifact = connector.fetch_and_verify(candidates[0])
        self.assertTrue(artifact.checksum_verified)
        self.assertGreaterEqual(_artifact_row_count(artifact), 360)


if __name__ == "__main__":
    unittest.main(verbosity=2)
