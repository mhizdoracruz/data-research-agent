"""
STAGE A: SECTOR-AGNOSTIC MULTI-WAREHOUSE CONNECTOR & FORENSIC INTEGRITY ENGINE
(api/warehouses.py) — Full C01–C23 Hardened Implementation.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import time
import uuid
from abc import ABC, abstractmethod
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
import pandas as pd
from pydantic import BaseModel, Field

from agent.tools import research_tools

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_ARTIFACTS_DIR = PROJECT_ROOT / "data" / "raw" / "warehouses" / "original_bytes"
PROCESSED_TABLES_DIR = PROJECT_ROOT / "data" / "processed" / "warehouses"
RAW_ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
PROCESSED_TABLES_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# 1. SCHEMAS & GRANULAR VERIFICATION MODELS
# ============================================================

SourceClassification = Literal[
    "official_api",
    "official_institutional_repository",
    "academic_journal_repository",
    "open_dataset_repository",
    "commercial_aggregator",
    "general_informational_website",
]

DatasetQualification = Literal[
    "direct_api_endpoint",
    "direct_tabular_file",
    "verified_repository_endpoint",
    "unverified_landing_page_downgraded",
    "rejected_non_dataset",
]

FormatSupportStatus = Literal[
    "tabular_supported",
    "structured_json_supported",
    "geospatial_unsupported",
    "scientific_binary_unsupported",
    "document_or_webpage_rejected",
    "unknown_format",
]


class ResearchRequirements(BaseModel):
    raw_query: str
    core_tokens: list[str]
    bigrams: list[str]
    expanded_terms: list[str]
    target_variables: list[str] = Field(default_factory=list)
    start_year: int | None = None
    end_year: int | None = None
    requested_granularity: Literal["daily", "monthly", "quarterly", "annual", "unspecified"] = "unspecified"


class GeographyResolution(BaseModel):
    status: Literal["explicit_location", "global_scope", "ambiguous", "unspecified"]
    iso3: str | None = None
    location_name: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    resolution_method: Literal[
        "explicit_coordinates",
        "explicit_iso3",
        "local_gazetteer",
        "live_geocoding_api",
        "regional_aggregate",
        "global_keyword",
        "unresolved_or_ambiguous",
    ] = "unresolved_or_ambiguous"
    clarification_needed: bool = False
    clarification_options: list[str] = Field(default_factory=list)
    clarification_prompt: str | None = None


class SourceQualificationLog(BaseModel):
    url: str
    title: str
    decision: Literal["accepted", "downgraded", "rejected"]
    source_classification: SourceClassification
    qualification: DatasetQualification
    reason: str


class RankingBreakdown(BaseModel):
    total_score: float
    topic_score: float
    variable_score: float
    geography_score: float
    temporal_score: float
    quality_credibility_score: float
    explanation: str


class WarehouseDatasetOption(BaseModel):
    candidate_id: str
    provider_key: str
    warehouse_name: str
    source_classification: SourceClassification
    qualification: DatasetQualification
    publisher: str
    license_info: str
    license_verification: Literal["explicit_api_license", "domain_policy_inferred", "unverified_check_source"]
    title: str
    description: str = ""
    variables_preview: list[str] = Field(default_factory=list)
    detected_format: str = "unknown"
    format_support: FormatSupportStatus = "tabular_supported"
    source_url: str
    coverage_start_year: int | None = None
    coverage_end_year: int | None = None
    verified_observation_count: int | None = None
    coverage_note: str = ""
    ranking: RankingBreakdown | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TransformationRecord(BaseModel):
    step: str
    details: str
    timestamp_utc: str


class VerifiedDatasetArtifact(BaseModel):
    dataset_id: str
    provider_key: str
    warehouse_name: str
    publisher: str
    source_classification: SourceClassification
    license_info: str
    license_verification: Literal["explicit_api_license", "domain_policy_inferred", "unverified_check_source"]
    source_url: str
    original_filename: str = ""
    original_format: str = "unknown"
    raw_bytes_path: str = ""
    processed_table_path: str = ""
    retrieved_at_utc: str
    file_size_bytes: int = 0
    sha256_checksum: str = ""
    checksum_verified: bool = False
    retrieval_status: Literal["retrieved_ok", "retrieval_failed"]
    checksum_status: Literal["sha256_verified_match", "sha256_mismatch", "not_applicable_failed_retrieval"]
    source_identity_status: Literal[
        "tls_official_api_host",
        "tls_institutional_domain",
        "unverified_third_party_host",
        "unverified_failed_retrieval",
    ]
    data_validation_status: Literal["validated_tabular_structure", "validation_failed", "not_validated"]
    failure_reason: str | None = None
    validation_notes: list[str] = Field(default_factory=list)
    row_count: int = 0
    column_count: int = 0
    columns: list[str] = Field(default_factory=list)
    column_dtypes: dict[str, str] = Field(default_factory=dict)
    missing_cell_count: int = 0
    temporal_gap_count: int = 0
    data_coverage: str = ""
    environmental_metadata: dict[str, Any] = Field(default_factory=dict)
    transformations: list[TransformationRecord] = Field(default_factory=list)


class ProviderError(BaseModel):
    provider_key: str
    warehouse_name: str
    error_category: Literal[
        "timeout",
        "rate_limit",
        "api_error",
        "invalid_response",
        "no_matching_dataset",
        "location_required",
        "invalid_parameters",
        "download_failure",
        "unexpected_provider_exception",
    ]
    message: str


class ProviderExecutionDiagnostic(BaseModel):
    provider_key: str
    warehouse_name: str
    status: Literal["success", "partial_or_warning", "failed", "skipped"]
    duration_seconds: float
    candidates_returned: int
    candidates_rejected: int = 0
    error: ProviderError | None = None


class DiscoveryResponse(BaseModel):
    research_question: str
    requirements: ResearchRequirements
    geography: GeographyResolution
    grouped_warehouses: dict[str, list[WarehouseDatasetOption]]
    ranked_candidates: list[WarehouseDatasetOption]
    qualification_diagnostics: list[SourceQualificationLog] = Field(default_factory=list)
    provider_diagnostics: list[ProviderExecutionDiagnostic] = Field(default_factory=list)
    provider_errors: list[ProviderError] = Field(default_factory=list)
    duplicates_removed: int = 0
    top5_mean_heuristic_score: float = 0.0
    qualified_candidate_ratio: float = 0.0


# ============================================================
# 2. TOPIC & RESEARCH REQUIREMENT EXTRACTOR (C16)
# ============================================================

class ResearchRequirementExtractor:
    """Extracts domain-unrestricted keywords, phrases, synonyms, variables, and time windows."""

    _STOPWORDS = {
        "a", "an", "the", "and", "or", "but", "if", "then", "else", "when",
        "at", "by", "for", "with", "about", "against", "between", "into",
        "through", "during", "before", "after", "above", "below", "to", "from",
        "up", "down", "in", "out", "on", "off", "over", "under", "again",
        "further", "once", "here", "there", "where", "why", "how", "all",
        "any", "both", "each", "few", "more", "most", "other", "some", "such",
        "no", "nor", "not", "only", "own", "same", "so", "than", "too", "very",
        "can", "will", "just", "should", "now", "analyze", "analysis", "study",
        "research", "examine", "investigate", "trends", "trend", "data", "dataset",
        "datasets", "using", "show", "find", "get", "impact", "effect",
        "relationship", "across", "time", "years", "year",
    }

    _SYNONYMS: dict[str, list[str]] = {
        "rainfall": ["precipitation", "rainfall", "pluviometry"],
        "precipitation": ["rainfall", "precipitation"],
        "temperature": ["temperature", "thermal", "heat"],
        "mortality": ["mortality", "deaths", "fatality", "survival"],
        "child": ["child", "under-5", "infant", "pediatric"],
        "immunization": ["immunization", "vaccination", "vaccine", "measles", "dtp"],
        "literacy": ["literacy", "reading", "schooling"],
        "enrollment": ["enrollment", "enrolment", "attendance", "students"],
        "crop": ["crop", "agricultural", "harvest", "yield", "cereal"],
        "emissions": ["emissions", "co2", "carbon", "greenhouse"],
        "electricity": ["electricity", "power", "energy", "electrification"],
        "solar": ["solar", "photovoltaic", "radiation", "irradiance", "renewable"],
        "maritime": ["maritime", "shipping", "port", "container", "vessel", "cargo"],
        "inflation": ["inflation", "cpi", "consumer prices"],
        "unemployment": ["unemployment", "jobless", "labor force"],
        "gdp": ["gdp", "gross domestic product", "economic growth"],
        "poverty": ["poverty", "headcount", "income inequality"],
    }

    @classmethod
    def parse(cls, query: str) -> ResearchRequirements:
        lower = query.lower()
        years = [int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", lower)]
        start_year = min(years) if years else None
        end_year = max(years) if len(years) >= 2 else (years[0] if len(years) == 1 else None)

        granularity: Literal["daily", "monthly", "quarterly", "annual", "unspecified"] = "unspecified"
        if "daily" in lower:
            granularity = "daily"
        elif "monthly" in lower:
            granularity = "monthly"
        elif "quarterly" in lower:
            granularity = "quarterly"
        elif "annual" in lower or "yearly" in lower:
            granularity = "annual"

        cleaned = re.sub(r"[^\w\s-]", " ", lower)
        tokens = [t for t in cleaned.split() if len(t) >= 2 and t not in cls._STOPWORDS and not t.isdigit()]
        bigrams = [f"{tokens[i]} {tokens[i + 1]}" for i in range(len(tokens) - 1)]

        expanded: set[str] = set(tokens)
        for t in tokens:
            if t in cls._SYNONYMS:
                expanded.update(cls._SYNONYMS[t])

        return ResearchRequirements(
            raw_query=query,
            core_tokens=tokens,
            bigrams=bigrams,
            expanded_terms=sorted(expanded),
            target_variables=bigrams[:6],
            start_year=start_year,
            end_year=end_year,
            requested_granularity=granularity,
        )


# ============================================================
# 3. EXPANDED ISO-3166 & GEOCODING GEOGRAPHY RESOLVER (C11)
# ============================================================

class GeographyResolver:
    """Resolves ISO-3166 countries, sub-national cities (local + Open-Meteo geocoding), blocs, and ambiguities."""

    _GEOCODE_CACHE: dict[str, GeographyResolution | None] = {}

    _AMBIGUOUS_NAMES: dict[str, list[str]] = {
        "georgia": ["Georgia (Country — ISO3: GEO)", "Georgia (US State — ISO3: USA)"],
        "guinea": ["Guinea (West Africa — ISO3: GIN)", "Papua New Guinea (ISO3: PNG)", "Equatorial Guinea (ISO3: GNQ)"],
        "congo": ["Republic of the Congo (ISO3: COG)", "Democratic Republic of the Congo (ISO3: COD)"],
        "korea": ["South Korea / Republic of Korea (ISO3: KOR)", "North Korea / DPRK (ISO3: PRK)"],
    }

    _COUNTRIES: dict[str, tuple[str, str, float, float]] = {
        "nigeria": ("NGA", "Nigeria", 9.0820, 8.6753),
        "kenya": ("KEN", "Kenya", -0.0236, 37.9062),
        "ghana": ("GHA", "Ghana", 7.9465, -1.0232),
        "south africa": ("ZAF", "South Africa", -30.5595, 22.9375),
        "egypt": ("EGY", "Egypt", 26.8206, 30.8025),
        "ethiopia": ("ETH", "Ethiopia", 9.1450, 40.4897),
        "tanzania": ("TZA", "Tanzania", -6.3690, 34.8888),
        "uganda": ("UGA", "Uganda", 1.3733, 32.2903),
        "rwanda": ("RWA", "Rwanda", -1.9403, 29.8739),
        "senegal": ("SEN", "Senegal", 14.4974, -14.4524),
        "morocco": ("MAR", "Morocco", 31.7917, -7.0926),
        "algeria": ("DZA", "Algeria", 28.0339, 1.6596),
        "tunisia": ("TUN", "Tunisia", 33.8869, 9.5375),
        "cameroon": ("CMR", "Cameroon", 7.3697, 12.3547),
        "cote d'ivoire": ("CIV", "Cote d'Ivoire", 7.5400, -5.5471),
        "ivory coast": ("CIV", "Cote d'Ivoire", 7.5400, -5.5471),
        "zambia": ("ZMB", "Zambia", -13.1339, 27.8493),
        "zimbabwe": ("ZWE", "Zimbabwe", -19.0154, 29.1549),
        "botswana": ("BWA", "Botswana", -22.3285, 24.6849),
        "namibia": ("NAM", "Namibia", -22.9576, 18.4904),
        "mozambique": ("MOZ", "Mozambique", -18.6657, 35.5296),
        "angola": ("AGO", "Angola", -11.2027, 17.8739),
        "sudan": ("SDN", "Sudan", 12.8628, 30.2176),
        "india": ("IND", "India", 20.5937, 78.9629),
        "china": ("CHN", "China", 35.8617, 104.1954),
        "brazil": ("BRA", "Brazil", -14.2350, -51.9253),
        "argentina": ("ARG", "Argentina", -38.4161, -63.6167),
        "chile": ("CHL", "Chile", -35.6751, -71.5430),
        "colombia": ("COL", "Colombia", 4.5709, -74.2973),
        "peru": ("PER", "Peru", -9.1900, -75.0152),
        "mexico": ("MEX", "Mexico", 23.6345, -102.5528),
        "united states": ("USA", "United States", 37.0902, -95.7129),
        "usa": ("USA", "United States", 37.0902, -95.7129),
        "united kingdom": ("GBR", "United Kingdom", 55.3781, -3.4360),
        "uk": ("GBR", "United Kingdom", 55.3781, -3.4360),
        "germany": ("DEU", "Germany", 51.1657, 10.4515),
        "france": ("FRA", "France", 46.2276, 2.2137),
        "italy": ("ITA", "Italy", 41.8719, 12.5674),
        "spain": ("ESP", "Spain", 40.4637, -3.7492),
        "portugal": ("PRT", "Portugal", 39.3999, -8.2245),
        "netherlands": ("NLD", "Netherlands", 52.1326, 5.2913),
        "belgium": ("BEL", "Belgium", 50.5039, 4.4699),
        "switzerland": ("CHE", "Switzerland", 46.8182, 8.2275),
        "austria": ("AUT", "Austria", 47.5162, 14.5501),
        "poland": ("POL", "Poland", 51.9194, 19.1451),
        "ukraine": ("UKR", "Ukraine", 48.3794, 31.1656),
        "norway": ("NOR", "Norway", 60.4720, 8.4689),
        "sweden": ("SWE", "Sweden", 60.1282, 18.6435),
        "finland": ("FIN", "Finland", 61.9241, 25.7482),
        "denmark": ("DNK", "Denmark", 56.2639, 9.5018),
        "japan": ("JPN", "Japan", 36.2048, 138.2529),
        "south korea": ("KOR", "South Korea", 35.9078, 127.7669),
        "canada": ("CAN", "Canada", 56.1304, -106.3468),
        "australia": ("AUS", "Australia", -25.2744, 133.7751),
        "new zealand": ("NZL", "New Zealand", -40.9006, 174.8860),
        "indonesia": ("IDN", "Indonesia", -0.7893, 113.9213),
        "malaysia": ("MYS", "Malaysia", 4.2105, 101.9758),
        "thailand": ("THA", "Thailand", 15.8700, 100.9925),
        "philippines": ("PHL", "Philippines", 12.8797, 121.7740),
        "vietnam": ("VNM", "Vietnam", 14.0583, 108.2772),
        "bangladesh": ("BGD", "Bangladesh", 23.6850, 90.3563),
        "pakistan": ("PAK", "Pakistan", 30.3753, 69.3451),
        "sri lanka": ("LKA", "Sri Lanka", 7.8731, 80.7718),
        "nepal": ("NPL", "Nepal", 28.3949, 84.1240),
        "saudi arabia": ("SAU", "Saudi Arabia", 23.8859, 45.0792),
        "united arab emirates": ("ARE", "United Arab Emirates", 23.4241, 53.8478),
        "uae": ("ARE", "United Arab Emirates", 23.4241, 53.8478),
        "qatar": ("QAT", "Qatar", 25.3548, 51.1839),
        "israel": ("ISR", "Israel", 31.0461, 34.8516),
        "turkey": ("TUR", "Turkey", 38.9637, 35.2433),
        "russia": ("RUS", "Russia", 61.5240, 105.3188),
    }

    _ISO2_TO_ISO3: dict[str, str] = {
        "NG": "NGA", "KE": "KEN", "GH": "GHA", "ZA": "ZAF", "EG": "EGY", "ET": "ETH",
        "TZ": "TZA", "UG": "UGA", "RW": "RWA", "SN": "SEN", "MA": "MAR", "IN": "IND",
        "CN": "CHN", "BR": "BRA", "AR": "ARG", "CL": "CHL", "CO": "COL", "PE": "PER",
        "MX": "MEX", "US": "USA", "GB": "GBR", "DE": "DEU", "FR": "FRA", "IT": "ITA",
        "ES": "ESP", "NL": "NLD", "NO": "NOR", "SE": "SWE", "JP": "JPN", "KR": "KOR",
        "CA": "CAN", "AU": "AUS", "ID": "IDN", "VN": "VNM", "BD": "BGD", "PK": "PAK",
        "SA": "SAU", "TR": "TUR", "CH": "CHE", "SG": "SGP", "AE": "ARE", "IL": "ISR",
    }

    _AGGREGATES: dict[str, tuple[str, str]] = {
        "sub-saharan africa": ("SSF", "Sub-Saharan Africa"),
        "africa": ("SSF", "Africa / Sub-Saharan Africa"),
        "european union": ("EUU", "European Union"),
        "europe": ("ECS", "Europe & Central Asia"),
        "latin america": ("LCN", "Latin America & Caribbean"),
        "east asia": ("EAS", "East Asia & Pacific"),
        "south asia": ("SAS", "South Asia"),
        "middle east": ("MEA", "Middle East & North Africa"),
        "north america": ("NAC", "North America"),
        "oecd": ("OED", "OECD Members"),
        "low income": ("LIC", "Low-Income Countries"),
        "high income": ("HIC", "High-Income Countries"),
    }

    _CITIES: dict[str, tuple[str, str, float, float]] = {
        "lagos": ("NGA", "Lagos, Nigeria", 6.5244, 3.3792),
        "port harcourt": ("NGA", "Port Harcourt, Nigeria", 4.8156, 7.0498),
        "abuja": ("NGA", "Abuja, Nigeria", 9.0765, 7.3986),
        "kano": ("NGA", "Kano, Nigeria", 12.0022, 8.5920),
        "oron": ("NGA", "Oron, Akwa Ibom, Nigeria", 4.8217, 8.2350),
        "nairobi": ("KEN", "Nairobi, Kenya", -1.2921, 36.8219),
        "mombasa": ("KEN", "Mombasa, Kenya", -4.0435, 39.6682),
        "accra": ("GHA", "Accra, Ghana", 5.6037, -0.1870),
        "johannesburg": ("ZAF", "Johannesburg, South Africa", -26.2041, 28.0473),
        "cape town": ("ZAF", "Cape Town, South Africa", -33.9249, 18.4241),
        "cairo": ("EGY", "Cairo, Egypt", 30.0444, 31.2357),
        "addis ababa": ("ETH", "Addis Ababa, Ethiopia", 9.0054, 38.7636),
        "kigali": ("RWA", "Kigali, Rwanda", -1.9441, 30.0619),
        "london": ("GBR", "London, United Kingdom", 51.5072, -0.1276),
        "new york": ("USA", "New York, United States", 40.7128, -74.0060),
        "san francisco": ("USA", "San Francisco, United States", 37.7749, -122.4194),
        "new delhi": ("IND", "New Delhi, India", 28.6139, 77.2090),
        "mumbai": ("IND", "Mumbai, India", 19.0760, 72.8777),
        "tokyo": ("JPN", "Tokyo, Japan", 35.6762, 139.6503),
        "sao paulo": ("BRA", "Sao Paulo, Brazil", -23.5505, -46.6333),
        "rotterdam": ("NLD", "Rotterdam, Netherlands", 51.9244, 4.4777),
        "singapore": ("SGP", "Singapore", 1.3521, 103.8198),
        "zurich": ("CHE", "Zurich, Switzerland", 47.3769, 8.5417),
        "geneva": ("CHE", "Geneva, Switzerland", 46.2044, 6.1432),
        "dubai": ("ARE", "Dubai, United Arab Emirates", 25.2048, 55.2708),
    }

    @classmethod
    def _geocode_place_candidate(cls, candidate_phrase: str) -> GeographyResolution | None:
        """C11: Resolve unlisted cities/places via Open-Meteo Geocoding API with caching."""
        key = candidate_phrase.strip().lower()
        if key in cls._GEOCODE_CACHE:
            return cls._GEOCODE_CACHE[key]
        try:
            resp = httpx.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": candidate_phrase, "count": 1, "language": "en", "format": "json"},
                timeout=6.0,
            )
            if resp.status_code == 200:
                results = resp.json().get("results") or []
                if results:
                    top = results[0]
                    iso2 = str(top.get("country_code", "")).upper()
                    iso3 = cls._ISO2_TO_ISO3.get(iso2)
                    name = str(top.get("name", candidate_phrase))
                    country = str(top.get("country", ""))
                    label = f"{name}, {country}".strip(", ")
                    res = GeographyResolution(
                        status="explicit_location",
                        iso3=iso3,
                        location_name=label,
                        latitude=float(top["latitude"]),
                        longitude=float(top["longitude"]),
                        resolution_method="live_geocoding_api",
                    )
                    cls._GEOCODE_CACHE[key] = res
                    return res
        except Exception:
            pass
        cls._GEOCODE_CACHE[key] = None
        return None

    @classmethod
    def resolve(
        cls,
        topic: str,
        explicit_iso3: str | None = None,
        explicit_lat: float | None = None,
        explicit_lon: float | None = None,
        enable_live_geocoding: bool = True,
    ) -> GeographyResolution:
        lower = topic.lower()

        if explicit_lat is not None and explicit_lon is not None:
            if not (-90.0 <= explicit_lat <= 90.0 and -180.0 <= explicit_lon <= 180.0):
                return GeographyResolution(
                    status="ambiguous",
                    clarification_needed=True,
                    clarification_prompt=f"Invalid coordinates ({explicit_lat}, {explicit_lon}).",
                )
            return GeographyResolution(
                status="explicit_location",
                iso3=explicit_iso3.upper() if explicit_iso3 else None,
                location_name=f"Coordinates ({explicit_lat:.4f}, {explicit_lon:.4f})",
                latitude=explicit_lat,
                longitude=explicit_lon,
                resolution_method="explicit_coordinates",
            )

        if explicit_iso3 and explicit_iso3.strip():
            code = explicit_iso3.strip().upper()
            if code == "WLD":
                return GeographyResolution(
                    status="global_scope",
                    iso3="WLD",
                    location_name="World (Global)",
                    resolution_method="explicit_iso3",
                )
            for _, (c_iso, c_name, lat, lon) in cls._COUNTRIES.items():
                if c_iso == code:
                    return GeographyResolution(
                        status="explicit_location",
                        iso3=c_iso,
                        location_name=c_name,
                        latitude=lat,
                        longitude=lon,
                        resolution_method="explicit_iso3",
                    )
            return GeographyResolution(
                status="explicit_location",
                iso3=code,
                location_name=code,
                resolution_method="explicit_iso3",
            )

        for city, (iso3, label, lat, lon) in cls._CITIES.items():
            if re.search(rf"\b{re.escape(city)}\b", lower):
                return GeographyResolution(
                    status="explicit_location",
                    iso3=iso3,
                    location_name=label,
                    latitude=lat,
                    longitude=lon,
                    resolution_method="local_gazetteer",
                )

        for country, (iso3, label, lat, lon) in cls._COUNTRIES.items():
            if re.search(rf"\b{re.escape(country)}\b", lower):
                return GeographyResolution(
                    status="explicit_location",
                    iso3=iso3,
                    location_name=label,
                    latitude=lat,
                    longitude=lon,
                    resolution_method="local_gazetteer",
                )

        for amb_term, options in cls._AMBIGUOUS_NAMES.items():
            if re.search(rf"\b{re.escape(amb_term)}\b", lower):
                return GeographyResolution(
                    status="ambiguous",
                    clarification_needed=True,
                    clarification_options=options,
                    clarification_prompt=f"Ambiguous location '{amb_term.title()}'. Specify which jurisdiction you mean.",
                )

        for agg, (iso3, label) in cls._AGGREGATES.items():
            if re.search(rf"\b{re.escape(agg)}\b", lower):
                return GeographyResolution(
                    status="explicit_location",
                    iso3=iso3,
                    location_name=label,
                    resolution_method="regional_aggregate",
                )

        if any(w in lower for w in ("global", "world", "worldwide", "international", "planetary")):
            return GeographyResolution(
                status="global_scope",
                iso3="WLD",
                location_name="World (Global)",
                resolution_method="global_keyword",
            )

        # C11: Extract capitalized proper place candidates after prepositions ("in Geneva", "near Enugu")
        if enable_live_geocoding:
            prep_matches = re.findall(r"\b(?:in|at|near|across|for)\s+([A-Z][a-zA-Z-]+(?:\s+[A-Z][a-zA-Z-]+)?)", topic)
            for candidate_place in prep_matches:
                if candidate_place.lower() not in {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"}:
                    geocoded = cls._geocode_place_candidate(candidate_place)
                    if geocoded is not None:
                        return geocoded

        return GeographyResolution(
            status="unspecified",
            iso3=None,
            location_name=None,
            clarification_needed=True,
            clarification_prompt="No country, city, or global scope specified. Provide a geography or explicitly select Global ('WLD').",
        )


# ============================================================
# 4. STRICT SOURCE QUALIFICATION & LICENSING REGISTRY (C05, C06)
# ============================================================

class SourceClassificationRegistry:
    """Strictly qualifies dataset endpoints vs. unverified landing pages and avoids assumed licenses."""

    _SOCIAL_OR_NON_DATA_HOSTS = {
        "linkedin.com", "facebook.com", "twitter.com", "x.com", "instagram.com",
        "youtube.com", "tiktok.com", "medium.com", "quora.com", "reddit.com",
        "wikipedia.org", "britannica.com", "investopedia.com",
    }

    _INSTITUTIONAL_DOMAINS: dict[str, tuple[str, str]] = {
        "worldbank.org": ("World Bank Group", "World Bank Open Data Terms (verify dataset-level license)"),
        "who.int": ("World Health Organization (WHO)", "WHO Data Terms (verify dataset-level license)"),
        "fao.org": ("Food and Agriculture Organization (FAO)", "FAO Statistical Terms (verify dataset-level license)"),
        "unesco.org": ("UNESCO Institute for Statistics", "UNESCO Data Terms (verify dataset-level license)"),
        "imf.org": ("International Monetary Fund (IMF)", "IMF Data Terms"),
        "oecd.org": ("OECD Data Repository", "OECD Terms & Conditions"),
        "noaa.gov": ("NOAA National Centers for Environmental Information", "US Government Public Domain"),
        "nasa.gov": ("NASA Earth Science Data Systems", "NASA Open Data Policy"),
        "nih.gov": ("National Institutes of Health (NIH / NCBI)", "Repository-Specific Terms (verify article/dataset license)"),
        "cdc.gov": ("Centers for Disease Control and Prevention (CDC)", "US Government Public Domain"),
        "europa.eu": ("Eurostat / European Union Open Data", "EU Open Data Policy"),
        "data.gov": ("Data.gov US Open Data Portal", "Open Government Terms"),
        "fas.usda.gov": ("USDA Foreign Agricultural Service", "USDA Public Domain"),
        "stlouisfed.org": ("Federal Reserve Bank of St. Louis (FRED)", "FRED Third-Party Series Terms"),
    }

    _ACADEMIC_REPOS: dict[str, str] = {
        "plos.org": "PLOS Academic Journals",
        "nature.com": "Nature Research / Scientific Data",
        "sciencedirect.com": "Elsevier / ScienceDirect",
        "mdpi.com": "MDPI Open Access Journals",
        "arxiv.org": "arXiv Open Research Archive",
        "springer.com": "Springer Nature",
    }

    _OPEN_DATA_REPOS: dict[str, str] = {
        "kaggle.com": "Kaggle Datasets",
        "github.com": "GitHub Repository",
        "githubusercontent.com": "GitHub Raw Content",
        "zenodo.org": "Zenodo Research Repository",
        "figshare.com": "Figshare Research Repository",
        "humdata.org": "UN OCHA Humanitarian Data Exchange (HDX)",
        "ourworldindata.org": "Our World in Data",
        "dataful.in": "Dataful Datasets",
        "africa-energy-portal.org": "Africa Energy Portal",
    }

    _COMMERCIAL_AGGREGATORS: dict[str, str] = {
        "tradingeconomics.com": "Trading Economics (Commercial Aggregator)",
        "ceicdata.com": "CEIC Data (Commercial Aggregator)",
        "statista.com": "Statista (Commercial Aggregator)",
        "focus-economics.com": "FocusEconomics",
        "theglobaleconomy.com": "TheGlobalEconomy.com",
    }

    @classmethod
    def _match_domain(cls, host: str, mapping: dict[str, Any]) -> Any | None:
        for domain, val in mapping.items():
            if host == domain or host.endswith(f".{domain}"):
                return val
        return None

    @classmethod
    def evaluate(cls, url: str, title: str, snippet: str) -> tuple[
        SourceClassification,
        DatasetQualification,
        str,
        str,
        Literal["explicit_api_license", "domain_policy_inferred", "unverified_check_source"],
        str,
        FormatSupportStatus,
        SourceQualificationLog,
    ]:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower()
        query_str = parsed.query.lower()
        combined = f"{title} {snippet}".lower()

        for blocked in cls._SOCIAL_OR_NON_DATA_HOSTS:
            if host == blocked or host.endswith(f".{blocked}"):
                log = SourceQualificationLog(
                    url=url,
                    title=title,
                    decision="rejected",
                    source_classification="general_informational_website",
                    qualification="rejected_non_dataset",
                    reason=f"Rejected non-warehouse social/encyclopedic host '{host}'.",
                )
                return (
                    "general_informational_website",
                    "rejected_non_dataset",
                    host,
                    "Not Applicable",
                    "unverified_check_source",
                    "webpage",
                    "document_or_webpage_rejected",
                    log,
                )

        fmt = "html_table"
        fmt_support: FormatSupportStatus = "tabular_supported"
        if path.endswith(".csv") or "format=csv" in query_str:
            fmt, fmt_support = "csv", "tabular_supported"
        elif path.endswith(".tsv"):
            fmt, fmt_support = "tsv", "tabular_supported"
        elif path.endswith((".xlsx", ".xls")):
            fmt, fmt_support = "excel", "tabular_supported"
        elif path.endswith((".jsonl", ".ndjson")):
            fmt, fmt_support = "jsonl", "structured_json_supported"
        elif path.endswith(".json") or "format=json" in query_str:
            fmt, fmt_support = "json", "structured_json_supported"
        elif path.endswith(".parquet"):
            fmt, fmt_support = "parquet", "tabular_supported"
        elif path.endswith((".geojson", ".shp", ".kml", ".gpkg")):
            fmt, fmt_support = "geospatial", "geospatial_unsupported"
        elif path.endswith((".nc", ".hdf5", ".h5", ".mat", ".fits")):
            fmt, fmt_support = "scientific_binary", "scientific_binary_unsupported"
        elif path.endswith(".pdf"):
            fmt, fmt_support = "pdf_document", "document_or_webpage_rejected"

        src_class: SourceClassification = "general_informational_website"
        publisher = host or "Unknown Publisher"
        license_info = "Unverified — inspect publisher dataset terms before redistribution"
        lic_verif: Literal["explicit_api_license", "domain_policy_inferred", "unverified_check_source"] = "unverified_check_source"

        if match := cls._match_domain(host, cls._INSTITUTIONAL_DOMAINS):
            src_class = "official_institutional_repository"
            publisher, license_info = match
            lic_verif = "domain_policy_inferred"
        elif host.endswith((".gov", ".gov.ng", ".go.ke", ".gov.in", ".gov.uk")):
            src_class = "official_institutional_repository"
            publisher = f"Government Agency ({host})"
            license_info = "Public Agency Portal — verify dataset reuse policy"
            lic_verif = "domain_policy_inferred"
        elif pub := cls._match_domain(host, cls._ACADEMIC_REPOS):
            src_class = "academic_journal_repository"
            publisher = pub
            license_info = "Academic Publisher Terms — verify supplementary file license"
        elif pub := cls._match_domain(host, cls._OPEN_DATA_REPOS):
            src_class = "open_dataset_repository"
            publisher = pub
            license_info = "Repository-Hosted Dataset — verify individual dataset license"
        elif pub := cls._match_domain(host, cls._COMMERCIAL_AGGREGATORS):
            src_class = "commercial_aggregator"
            publisher = pub
            license_info = "Commercial / Proprietary — subscription or attribution restrictions likely"

        direct_file = fmt in ("csv", "tsv", "excel", "json", "jsonl", "parquet")
        explicit_repo_path = any(seg in path for seg in ("/dataset/", "/datasets/", "/indicator/", "/api/", "/download/", "/records/"))
        concrete_table_cue = any(cue in combined for cue in ("download csv", "download data", "supplementary data", "supplementary table", "api endpoint"))

        if fmt_support in ("document_or_webpage_rejected", "geospatial_unsupported", "scientific_binary_unsupported"):
            qual: DatasetQualification = "rejected_non_dataset"
            decision: Literal["accepted", "downgraded", "rejected"] = "rejected"
            reason = f"Rejected unsupported/non-tabular format '{fmt}' ({fmt_support})."
        elif direct_file:
            qual = "direct_tabular_file"
            decision = "accepted"
            reason = f"Direct {fmt.upper()} file endpoint on {publisher}."
        elif src_class in ("official_institutional_repository", "open_dataset_repository") and (explicit_repo_path or concrete_table_cue):
            qual = "verified_repository_endpoint"
            decision = "accepted"
            reason = f"Verified dataset repository path/endpoint on {publisher}."
        elif src_class in ("official_institutional_repository", "open_dataset_repository", "academic_journal_repository", "commercial_aggregator") and concrete_table_cue:
            qual = "unverified_landing_page_downgraded"
            decision = "downgraded"
            reason = f"Landing page on {publisher} mentions downloadable data, but direct file/API URL was not yet confirmed."
        else:
            qual = "rejected_non_dataset"
            decision = "rejected"
            reason = f"Rejected '{host}': page lacks direct file extension, repository dataset path, or verified table cues (C05)."

        log = SourceQualificationLog(
            url=url,
            title=title,
            decision=decision,
            source_classification=src_class,
            qualification=qual,
            reason=reason,
        )
        return src_class, qual, publisher, license_info, lic_verif, fmt, fmt_support, log


# ============================================================
# 5. MULTI-FACTOR RELEVANCE RANKING ENGINE (C17–C19)
# ============================================================

class DatasetRelevanceRanker:
    """Computes explainable 6-factor relevance & completeness scores for every dataset candidate."""

    _SOURCE_WEIGHTS: dict[SourceClassification, float] = {
        "official_api": 0.85,
        "official_institutional_repository": 0.80,
        "open_dataset_repository": 0.72,
        "academic_journal_repository": 0.65,
        "commercial_aggregator": 0.45,
        "general_informational_website": 0.10,
    }

    @classmethod
    def rank(
        cls,
        req: ResearchRequirements,
        geo: GeographyResolution,
        opt: WarehouseDatasetOption,
    ) -> RankingBreakdown:
        haystack = f"{opt.title} {opt.description} {' '.join(opt.variables_preview)}".lower()

        core = set(req.core_tokens)
        expanded = set(req.expanded_terms)
        if core:
            core_hits = sum(1 for t in core if re.search(rf"\b{re.escape(t)}\b", haystack))
            exp_hits = sum(1 for t in expanded if re.search(rf"\b{re.escape(t)}\b", haystack))
            bigram_hits = sum(1 for bg in req.bigrams if bg in haystack)
            topic_score = min(1.0, (core_hits / len(core)) * 0.65 + min(0.25, 0.06 * exp_hits) + min(0.15, 0.08 * bigram_hits))
        else:
            topic_score = 0.5

        if opt.variables_preview:
            var_text = " ".join(opt.variables_preview).lower()
            var_hits = sum(1 for t in expanded if re.search(rf"\b{re.escape(t)}\b", var_text))
            variable_score = min(1.0, 0.40 + 0.20 * var_hits) if var_hits > 0 else 0.35
        else:
            variable_score = 0.50

        opt_iso = str(opt.metadata.get("iso3", "")).upper()
        if geo.status == "global_scope":
            geography_score = 1.0 if (opt_iso == "WLD" or "world" in haystack or "global" in haystack) else 0.45
        elif geo.status == "explicit_location":
            loc_tokens = [w for w in re.findall(r"[a-z]+", (geo.location_name or "").lower()) if len(w) >= 3]
            if (geo.iso3 and opt_iso == geo.iso3) or any(lt in haystack for lt in loc_tokens):
                geography_score = 1.0
            elif opt_iso == "WLD":
                geography_score = 0.35
            else:
                geography_score = 0.55
        else:
            geography_score = 0.50

        if req.start_year and opt.coverage_start_year and opt.coverage_end_year:
            req_end = req.end_year or req.start_year
            overlap_start = max(req.start_year, opt.coverage_start_year)
            overlap_end = min(req_end, opt.coverage_end_year)
            if overlap_end >= overlap_start:
                span = max(1, req_end - req.start_year + 1)
                temporal_score = min(1.0, (overlap_end - overlap_start + 1) / span)
            else:
                temporal_score = 0.15
        else:
            temporal_score = 0.75

        base_cred = cls._SOURCE_WEIGHTS.get(opt.source_classification, 0.5)
        obs_count = opt.verified_observation_count or 0

        completeness_score = (
            min(1.0, obs_count / 30.0)
            if obs_count > 0
            else 0.5
        )

        total = round(
            0.30 * topic_score
            + 0.15 * variable_score
            + 0.20 * geography_score
            + 0.10 * temporal_score
            + 0.10 * base_cred
            + 0.15 * completeness_score,
            4,
        )

        explanation = (
            f"Score {total:.2f}: "
            f"topic {topic_score:.2f}, "
            f"variables {variable_score:.2f}, "
            f"geography {geography_score:.2f}, "
            f"temporal {temporal_score:.2f}, "
            f"credibility {base_cred:.2f}, "
            f"completeness {completeness_score:.2f}."
        )

        return RankingBreakdown(
            total_score=total,
            topic_score=round(topic_score, 3),
            variable_score=round(variable_score, 3),
            geography_score=round(geography_score, 3),
            temporal_score=round(temporal_score, 3),
            quality_credibility_score=round(
                0.5 * base_cred + 0.5 * completeness_score,
                3,
            ),
            explanation=explanation,
        )


# ============================================================
# 6. FORMAT-AWARE PARSER & STRUCTURAL VALIDATOR (C08, C12, C13, C20)
# ============================================================

class DatasetParser:
    """Parses preserved raw bytes into separate analytical tables and validates structure & content."""

    @staticmethod
    def _validate_payload_signature(raw_bytes: bytes, claimed_fmt: str) -> None:
        """C12 & C20: Reject HTML pages disguised as CSV/JSON/Excel/Parquet before parsing."""
        if claimed_fmt in ("csv", "tsv", "json", "jsonl", "excel", "parquet"):
            head = raw_bytes[:512].lstrip().lower()
            if head.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<?xml")):
                raise ValueError(
                    f"Content-type mismatch: remote endpoint returned HTML/XML markup instead of a '{claimed_fmt}' dataset."
                )

    @staticmethod
    def parse_and_validate(
        raw_path: Path,
        fmt: str,
        metadata: dict[str, Any],
    ) -> tuple[pd.DataFrame, dict[str, Any], list[TransformationRecord], list[str]]:
        transformations: list[TransformationRecord] = []
        env_meta: dict[str, Any] = {}
        validation_notes: list[str] = []
        now = datetime.now(timezone.utc).isoformat()

        if fmt in ("geospatial", "scientific_binary", "pdf_document", "webpage_article", "webpage"):
            raise ValueError(f"Format '{fmt}' is non-tabular/unsupported for direct statistical table ingestion.")

        raw_bytes = raw_path.read_bytes()
        DatasetParser._validate_payload_signature(raw_bytes, fmt)

        if fmt == "csv":
            df = pd.read_csv(raw_path)
            transformations.append(TransformationRecord(step="parse_csv", details="Parsed raw CSV bytes.", timestamp_utc=now))
        elif fmt == "tsv":
            df = pd.read_csv(raw_path, sep="\t")
            transformations.append(TransformationRecord(step="parse_tsv", details="Parsed raw TSV bytes.", timestamp_utc=now))
        elif fmt == "excel":
            df = pd.read_excel(raw_path)
            transformations.append(TransformationRecord(step="parse_excel", details="Parsed first sheet of Excel workbook.", timestamp_utc=now))
        elif fmt == "parquet":
            df = pd.read_parquet(raw_path)
            transformations.append(TransformationRecord(step="parse_parquet", details="Parsed Apache Parquet file.", timestamp_utc=now))
        elif fmt == "jsonl":
            df = pd.read_json(raw_path, lines=True)
            transformations.append(TransformationRecord(step="parse_jsonl", details="Parsed JSON Lines records.", timestamp_utc=now))
        elif fmt == "json":
            raw_obj = json.loads(raw_path.read_text(encoding="utf-8"))
            if isinstance(raw_obj, list) and len(raw_obj) == 2 and isinstance(raw_obj[1], list):
                col_name = re.sub(r"[^a-zA-Z0-9]+", "_", metadata.get("indicator_name", "Indicator_Value")).strip("_")
                rows = [
                    {
                        "Year": int(item["date"]),
                        "Region": item.get("country", {}).get("value", metadata.get("iso3", "WLD")),
                        col_name: float(item["value"]),
                    }
                    for item in raw_obj[1]
                    if item.get("value") is not None
                ]
                df = pd.DataFrame(rows).sort_values("Year").reset_index(drop=True)
                transformations.append(
                    TransformationRecord(
                        step="normalize_world_bank_json",
                        details=f"Extracted {len(df)} non-null annual observations; mapped indicator to '{col_name}'.",
                        timestamp_utc=now,
                    )
                )
            elif isinstance(raw_obj, dict) and "daily" in raw_obj and isinstance(raw_obj["daily"], dict):
                env_meta = {
                    "latitude": raw_obj.get("latitude"),
                    "longitude": raw_obj.get("longitude"),
                    "elevation_m": raw_obj.get("elevation"),
                    "timezone": raw_obj.get("timezone"),
                    "daily_units": raw_obj.get("daily_units", {}),
                }
                df = pd.DataFrame(raw_obj["daily"])
                if "time" in df.columns:
                    df = df.rename(columns={"time": "Date"})
                transformations.append(
                    TransformationRecord(
                        step="normalize_open_meteo_daily_json",
                        details=f"Extracted {len(df)} unaggregated daily observations; preserved station elevation & units.",
                        timestamp_utc=now,
                    )
                )
            elif isinstance(raw_obj, list):
                df = pd.DataFrame(raw_obj)
                transformations.append(TransformationRecord(step="parse_json_array", details="Parsed JSON array of records.", timestamp_utc=now))
            else:
                df = pd.json_normalize(raw_obj)
                transformations.append(TransformationRecord(step="normalize_nested_json", details="Flattened nested JSON object.", timestamp_utc=now))
        elif fmt == "html_table":
            html_text = raw_path.read_text(encoding="utf-8", errors="ignore")
            tables = pd.read_html(io.StringIO(html_text))
            if not tables:
                raise ValueError("No structured HTML tables found in retrieved page.")
            df = max(tables, key=lambda t: t.shape[0] * t.shape[1])
            transformations.append(
                TransformationRecord(
                    step="extract_html_table",
                    details=f"Extracted largest HTML table ({df.shape[0]} rows x {df.shape[1]} cols).",
                    timestamp_utc=now,
                )
            )
        else:
            raise ValueError(f"Unsupported dataset format: {fmt}")

        # C08 & C13: Structural & semantic validation checks
        if df is None or df.empty:
            raise ValueError("Validation failed: parsed table has 0 rows.")
        if len(df.columns) < 2:
            raise ValueError("Validation failed: parsed table must have at least 2 columns.")
        if len(set(df.columns)) != len(df.columns):
            raise ValueError("Validation failed: duplicate column names detected.")

        # Drop completely empty rows/columns and log transformation if applied
        orig_shape = df.shape
        df = df.dropna(how="all").dropna(axis=1, how="all")
        if df.shape != orig_shape:
            transformations.append(
                TransformationRecord(
                    step="drop_all_null_axes",
                    details=f"Removed all-null rows/columns ({orig_shape} -> {df.shape}).",
                    timestamp_utc=now,
                )
            )

        numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
        if not numeric_cols:
            raise ValueError("Validation failed: dataset contains no numeric measurement columns.")

        missing_ratio = float(df.isna().mean().mean())
        if missing_ratio > 0.90:
            raise ValueError(f"Validation failed: table is {missing_ratio * 100:.1f}% empty (>90% threshold).")

        # Check for zero-variance numeric columns and warn
        for ncol in numeric_cols:
            if df[ncol].dropna().nunique() <= 1:
                validation_notes.append(f"Warning: numeric column '{ncol}' has zero variance (constant value).")

        validation_notes.append(f"Verified {len(df)} rows across {len(df.columns)} unique columns ({len(numeric_cols)} numeric).")
        validation_notes.append(f"Overall cell missingness: {missing_ratio * 100:.2f}%.")

        return df, env_meta, transformations, validation_notes


class IntegrityVerifier:
    @staticmethod
    def compute_sha256_bytes(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def verify_file_checksum(file_path: Path, expected_sha256: str) -> bool:
        h = hashlib.sha256()
        with file_path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest() == expected_sha256

    @staticmethod
    def write_bytes_atomically(target_path: Path, data: bytes) -> None:
        """C22: Atomic file persistence via temporary sibling + os.replace."""
        tmp_path = target_path.with_suffix(f"{target_path.suffix}.tmp.{uuid.uuid4().hex[:6]}")
        tmp_path.write_bytes(data)
        os.replace(tmp_path, target_path)


# ============================================================
# 7. PLUGGABLE WAREHOUSE PROVIDERS (C02, C03, C04, C12)
# ============================================================

# ============================================================
# 6B. RESILIENT HTTP RETRY / RATE-LIMIT BACKOFF ENGINE (v1.2)
# ============================================================

_RETRYABLE_HTTP_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})


def _parse_retry_after_seconds(header_val: str | None, max_wait: float = 10.0) -> float | None:
    if not header_val:
        return None
    raw = header_val.strip()
    try:
        secs = float(raw)
        if secs >= 0:
            return min(max_wait, max(0.05, secs))
    except ValueError:
        pass
    return None


def _http_get_with_retry(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    timeout: float = 25.0,
    follow_redirects: bool = False,
    client: httpx.Client | None = None,
    max_attempts: int = 4,
    base_delay: float = 0.5,
) -> httpx.Response:
    """
    Execute an idempotent HTTP GET with exponential backoff, jitter, and Retry-After support
    for HTTP 429 and transient 5xx / timeout errors.
    """
    import random

    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            kwargs: dict[str, Any] = {"timeout": timeout}
            if params is not None:
                kwargs["params"] = params
            if follow_redirects:
                kwargs["follow_redirects"] = True

            if client is not None:
                resp = client.get(url, **kwargs)
            else:
                resp = httpx.get(url, **kwargs)

            if resp.status_code in _RETRYABLE_HTTP_STATUSES and attempt < max_attempts:
                retry_after = _parse_retry_after_seconds(resp.headers.get("Retry-After"))
                if retry_after is not None:
                    wait_s = retry_after
                else:
                    jitter = random.uniform(0.05, 0.25)
                    wait_s = min(8.0, base_delay * (2 ** (attempt - 1)) + jitter)
                time.sleep(wait_s)
                continue

            resp.raise_for_status()
            return resp

        except httpx.HTTPStatusError as exc:
            last_exc = exc
            code = exc.response.status_code if exc.response is not None else 0
            if code in _RETRYABLE_HTTP_STATUSES and attempt < max_attempts:
                retry_after = (
                    _parse_retry_after_seconds(exc.response.headers.get("Retry-After"))
                    if exc.response is not None
                    else None
                )
                wait_s = retry_after if retry_after is not None else min(8.0, base_delay * (2 ** (attempt - 1)))
                time.sleep(wait_s)
                continue
            raise
        except (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError) as exc:
            last_exc = exc
            if attempt < max_attempts:
                jitter = random.uniform(0.05, 0.25)
                wait_s = min(8.0, base_delay * (2 ** (attempt - 1)) + jitter)
                time.sleep(wait_s)
                continue
            raise

    assert last_exc is not None
    raise last_exc


class WarehouseProvider(ABC):
    provider_key: str
    warehouse_name: str

    @abstractmethod
    def search(
        self,
        req: ResearchRequirements,
        geography: GeographyResolution,
        limit: int = 4,
    ) -> tuple[list[WarehouseDatasetOption], list[SourceQualificationLog], ProviderError | None]:
        """Discover candidate datasets with qualification logs and structured error reporting."""

    @abstractmethod
    def fetch_raw_bytes(self, option: WarehouseDatasetOption) -> tuple[bytes, str, str]:
        """Retrieve exact unmodified bytes, original filename, and canonical format."""


class WorldBankDynamicProvider(WarehouseProvider):
    """Live paginated World Bank API discovery with disk/memory catalog cache & complete series pagination."""

    provider_key = "world_bank_api"
    warehouse_name = "World Bank Open Data (Live Cross-Sector API)"
    _CATALOG_CACHE: list[tuple[str, str, str]] | None = None
    _DISK_CACHE_PATH = PROCESSED_TABLES_DIR / "_wb_indicator_catalog_cache.json"

    _FALLBACK_INDEX = [
        ("SH.DYN.MORT", "Mortality rate, under-5 (per 1,000 live births)", "Health"),
        ("SH.IMM.MEAS", "Immunization, measles (% of children ages 12-23 months)", "Health"),
        ("SE.PRM.ENRR", "School enrollment, primary (% gross)", "Education"),
        ("SE.ADT.LITR.ZS", "Literacy rate, adult total (% of people ages 15 and above)", "Education"),
        ("AG.PRD.CROP.XD", "Crop production index (2014-2016 = 100)", "Agriculture"),
        ("EN.ATM.CO2E.PC", "CO2 emissions (metric tons per capita)", "Environment"),
        ("EG.ELC.ACCS.ZS", "Access to electricity (% of population)", "Energy & Engineering"),
        ("IS.SHP.GOOD.TU", "Container port traffic (TEU: 20 foot equivalent units)", "Maritime & Trade"),
        ("FP.CPI.TOTL.ZG", "Inflation, consumer prices (annual %)", "Macroeconomics"),
        ("NY.GDP.MKTP.KD.ZG", "GDP growth (annual %)", "Macroeconomics"),
    ]

    @classmethod
    def _load_full_catalog(cls) -> tuple[list[tuple[str, str, str]], ProviderError | None]:
        if cls._CATALOG_CACHE is not None:
            return cls._CATALOG_CACHE, None

        if cls._DISK_CACHE_PATH.is_file():
            age_seconds = time.time() - cls._DISK_CACHE_PATH.stat().st_mtime
            if age_seconds < 86400:
                try:
                    cached_rows = json.loads(cls._DISK_CACHE_PATH.read_text(encoding="utf-8"))
                    if isinstance(cached_rows, list) and len(cached_rows) > 100:
                        cls._CATALOG_CACHE = [(r[0], r[1], r[2]) for r in cached_rows]
                        return cls._CATALOG_CACHE, None
                except Exception:
                    pass

        catalog: list[tuple[str, str, str]] = []
        err: ProviderError | None = None
        try:
            with httpx.Client(timeout=15.0) as client:
                page = 1
                total_pages = 1
                while page <= total_pages:
                    resp = client.get(
                        "https://api.worldbank.org/v2/indicator",
                        params={"format": "json", "per_page": 5000, "page": page},
                    )
                    if resp.status_code == 429:
                        err = ProviderError(
                            provider_key=cls.provider_key,
                            warehouse_name=cls.warehouse_name,
                            error_category="rate_limit",
                            message="World Bank indicator API rate limit reached; used verified fallback index.",
                        )
                        break
                    resp.raise_for_status()
                    payload = resp.json()
                    if not isinstance(payload, list) or len(payload) < 2:
                        break
                    header = payload[0] if isinstance(payload[0], dict) else {}
                    total_pages = int(header.get("pages", 1))
                    for ind in payload[1]:
                        code = str(ind.get("id", "")).strip()
                        name = str(ind.get("name", "")).strip()
                        note = str(ind.get("sourceNote", "")).strip()[:240]
                        if code and name:
                            catalog.append((code, name, note))
                    page += 1
        except httpx.TimeoutException:
            err = ProviderError(
                provider_key=cls.provider_key,
                warehouse_name=cls.warehouse_name,
                error_category="timeout",
                message="Live World Bank indicator catalog timed out; used verified fallback index.",
            )
        except Exception as exc:
            err = ProviderError(
                provider_key=cls.provider_key,
                warehouse_name=cls.warehouse_name,
                error_category="api_error",
                message=f"Live World Bank API error ({exc}); used verified fallback index.",
            )

        if catalog and err is None:
            cls._CATALOG_CACHE = catalog
            try:
                cls._DISK_CACHE_PATH.write_text(json.dumps(catalog), encoding="utf-8")
            except Exception:
                pass
            return catalog, None

        return cls._FALLBACK_INDEX, err

    def _verify_series_availability(
        self,
        client: httpx.Client,
        iso3: str,
        code: str,
    ) -> tuple[int, int | None, int | None]:
        """Retrieve every page of a World Bank indicator series. Fails closed on error."""
        endpoint = f"https://api.worldbank.org/v2/country/{iso3}/indicator/{code}"
        observation_years: list[int] = []
        page = 1
        total_pages = 1

        try:
            while page <= total_pages:
                response = client.get(
                    endpoint,
                    params={
                        "format": "json",
                        "per_page": 1000,
                        "page": page,
                    },
                    timeout=10.0,
                )
                response.raise_for_status()
                payload = response.json()

                if (
                    not isinstance(payload, list)
                    or len(payload) < 2
                    or not isinstance(payload[0], dict)
                    or not isinstance(payload[1], list)
                ):
                    return 0, None, None

                header = payload[0]
                try:
                    total_pages = max(1, int(header.get("pages", 1)))
                except (TypeError, ValueError):
                    return 0, None, None

                if total_pages < page:
                    return 0, None, None

                for observation in payload[1]:
                    if not isinstance(observation, dict):
                        continue
                    value = observation.get("value")
                    obs_date = str(observation.get("date", "")).strip()
                    if value is None or not obs_date.isdigit():
                        continue
                    year = int(obs_date)
                    if 1000 <= year <= 9999:
                        observation_years.append(year)

                page += 1

            unique_years = sorted(set(observation_years))
            if not unique_years:
                return 0, None, None

            return len(unique_years), unique_years[0], unique_years[-1]

        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            return 0, None, None

    def search(
        self,
        req: ResearchRequirements,
        geography: GeographyResolution,
        limit: int = 4,
    ) -> tuple[list[WarehouseDatasetOption], list[SourceQualificationLog], ProviderError | None]:
        if not req.core_tokens:
            return [], [], None

        if geography.status in ("unspecified", "ambiguous") or not geography.iso3:
            return [], [], ProviderError(
                provider_key=self.provider_key,
                warehouse_name=self.warehouse_name,
                error_category="location_required",
                message=(
                    "World Bank indicator retrieval requires an explicit country, regional aggregate, "
                    "or explicit global scope ('global' / 'WLD')."
                ),
            )

        iso3 = geography.iso3
        region_label = geography.location_name or iso3
        core = set(req.core_tokens)
        expanded = set(req.expanded_terms)

        catalog, err = self._load_full_catalog()
        matched: list[tuple[int, str, str, str]] = []

        headline_prefixes = (
            "SH.", "SE.", "SP.", "AG.", "EN.",
            "EG.", "IS.", "NY.", "FP.",
        )

        breakdown_suffixes = (
            ".FE", ".MA", ".UR", ".RU",
            ".Q1", ".Q2", ".Q3", ".Q4", ".Q5",
        )

        for code, name, note in catalog:
            code_upper = code.upper()
            name_lower = name.lower()
            note_lower = note.lower()
            hay = f"{name_lower} {note_lower}"

            name_hits = sum(
                3 for t in core
                if re.search(rf"\b{re.escape(t)}\b", name_lower)
            )

            exp_name_hits = sum(
                2 for t in expanded
                if re.search(rf"\b{re.escape(t)}\b", name_lower)
            )

            note_hits = sum(
                1 for t in expanded
                if re.search(rf"\b{re.escape(t)}\b", hay)
            )

            is_sub_breakdown = (
                any(
                    tag in name_lower
                    for tag in (
                        "quintile",
                        "urban",
                        "rural",
                        "male",
                        "female",
                        "boys",
                        "girls",
                    )
                )
                or bool(
                    re.search(r"(?:,|:)\s*q[1-5]\b", name_lower)
                )
                or code_upper.startswith(("HD.", "5.1."))
                or code_upper.endswith(breakdown_suffixes)
            )

            is_headline_wdi = code_upper.startswith(headline_prefixes)

            structural_bonus = (
                -8 if is_sub_breakdown
                else 6 if is_headline_wdi
                else 0
            )

            score = (
                name_hits
                + exp_name_hits
                + note_hits
                + structural_bonus
            )

            if (name_hits + exp_name_hits) >= 2 or score >= 6:
                matched.append((score, code, name, note))

        matched.sort(key=lambda x: x[0], reverse=True)
        options: list[WarehouseDatasetOption] = []
        seen: set[str] = set()
        pool_target = max(limit * 2, 6)

        with httpx.Client(timeout=10.0) as verify_client:
            for _, code, name, desc in matched[:25]:
                if code in seen:
                    continue
                seen.add(code)
                obs_count, start_yr, end_yr = self._verify_series_availability(verify_client, iso3, code)
                if obs_count == 0:
                    continue

                url = f"https://api.worldbank.org/v2/country/{iso3}/indicator/{code}?format=json&per_page=1000"
                opt = WarehouseDatasetOption(
                    candidate_id=f"{self.provider_key}:{code}:{iso3}",
                    provider_key=self.provider_key,
                    warehouse_name=self.warehouse_name,
                    source_classification="official_api",
                    qualification="direct_api_endpoint",
                    publisher="World Bank Group",
                    license_info="CC BY 4.0 (World Bank Open Data API)",
                    license_verification="explicit_api_license",
                    title=f"{name} — {region_label}",
                    description=desc,
                    variables_preview=["Year", "Region", name],
                    detected_format="json",
                    format_support="structured_json_supported",
                    source_url=url,
                    coverage_start_year=start_yr,
                    coverage_end_year=end_yr,
                    verified_observation_count=obs_count,
                    coverage_note=f"Verified {obs_count} non-null annual observations ({start_yr}–{end_yr}) for {region_label}.",
                    metadata={"indicator_code": code, "indicator_name": name, "iso3": iso3},
                )
                opt.ranking = DatasetRelevanceRanker.rank(req, geography, opt)
                options.append(opt)
                if len(options) >= pool_target:
                    break

        options.sort(key=lambda o: o.ranking.total_score if o.ranking else 0.0, reverse=True)
        return options[:limit], [], err

    def fetch_raw_bytes(self, option: WarehouseDatasetOption) -> tuple[bytes, str, str]:
        code = option.metadata.get("indicator_code", "indicator")
        iso3 = option.metadata.get("iso3", "WLD")
        filename = f"worldbank_{code}_{iso3}.json"

        first_resp = _http_get_with_retry(option.source_url, timeout=45.0, max_attempts=4, base_delay=0.75)
        try:
            payload = first_resp.json()
        except Exception:
            return first_resp.content, filename, "json"

        if (
            isinstance(payload, list)
            and len(payload) >= 2
            and isinstance(payload[0], dict)
            and isinstance(payload[1], list)
        ):
            header = dict(payload[0])
            try:
                total_pages = max(1, int(header.get("pages", 1)))
            except (TypeError, ValueError):
                total_pages = 1

            if total_pages > 1:
                all_records = list(payload[1])
                parsed = urlparse(option.source_url)
                base_qs = dict(parse_qsl(parsed.query, keep_blank_values=True))
                max_pages = min(total_pages, 25)
                for page_num in range(2, max_pages + 1):
                    page_qs = dict(base_qs)
                    page_qs["page"] = str(page_num)
                    page_url = urlunparse(parsed._replace(query=urlencode(page_qs)))
                    page_resp = _http_get_with_retry(page_url, timeout=45.0, max_attempts=4, base_delay=0.75)
                    page_payload = page_resp.json()
                    if isinstance(page_payload, list) and len(page_payload) >= 2 and isinstance(page_payload[1], list):
                        all_records.extend(page_payload[1])

                header["page"] = 1
                header["pages"] = 1
                header["per_page"] = len(all_records)
                header["total"] = len(all_records)
                merged_bytes = json.dumps([header, all_records], ensure_ascii=False).encode("utf-8")
                return merged_bytes, filename, "json"

        return first_resp.content, filename, "json"


class OpenMeteoArchiveProvider(WarehouseProvider):
    """Historical ERA5 environmental archive with strict location, variable & date validation."""

    provider_key = "open_meteo_archive"
    warehouse_name = "Open-Meteo Historical Environmental Archive (ERA5)"

    _SUPPORTED_VARS: dict[str, tuple[str, str]] = {
        "temperature": ("temperature_2m_mean", "Mean Daily Temperature (°C)"),
        "heat": ("temperature_2m_max", "Max Daily Temperature (°C)"),
        "rainfall": ("precipitation_sum", "Daily Precipitation Sum (mm)"),
        "precipitation": ("precipitation_sum", "Daily Precipitation Sum (mm)"),
        "solar": ("shortwave_radiation_sum", "Daily Shortwave Solar Radiation (MJ/m²)"),
        "radiation": ("shortwave_radiation_sum", "Daily Shortwave Solar Radiation (MJ/m²)"),
        "wind": ("wind_speed_10m_max", "Max Daily Wind Speed (km/h)"),
    }

    def search(
        self,
        req: ResearchRequirements,
        geography: GeographyResolution,
        limit: int = 2,
    ) -> tuple[list[WarehouseDatasetOption], list[SourceQualificationLog], ProviderError | None]:
        expanded = set(req.expanded_terms)
        matched_vars: list[tuple[str, str]] = []
        for kw, pair in self._SUPPORTED_VARS.items():
            if kw in expanded and pair not in matched_vars:
                matched_vars.append(pair)

        if not matched_vars:
            return [], [], None

        if geography.latitude is None or geography.longitude is None:
            return [], [], ProviderError(
                provider_key=self.provider_key,
                warehouse_name=self.warehouse_name,
                error_category="location_required",
                message="Environmental reanalysis requires an explicit city, country, or latitude/longitude coordinates.",
            )

        yesterday = date.today() - timedelta(days=5)
        start_yr = max(1940, req.start_year or 2018)
        end_yr = min(yesterday.year, req.end_year or yesterday.year)
        if start_yr > end_yr or start_yr > yesterday.year:
            return [], [], ProviderError(
                provider_key=self.provider_key,
                warehouse_name=self.warehouse_name,
                error_category="invalid_parameters",
                message=f"Requested period ({req.start_year}–{req.end_year}) is outside Open-Meteo archive bounds (1940 to {yesterday}).",
            )

        start_date = f"{start_yr}-01-01"
        end_date = min(date(end_yr, 12, 31), yesterday).isoformat()
        daily_params = ",".join(v[0] for v in matched_vars)
        var_labels = [v[1] for v in matched_vars]

        url = (
            f"https://archive-api.open-meteo.com/v1/archive"
            f"?latitude={geography.latitude:.4f}&longitude={geography.longitude:.4f}"
            f"&start_date={start_date}&end_date={end_date}&daily={daily_params}&timezone=UTC"
        )
        loc_slug = re.sub(r"[^a-z0-9]+", "_", (geography.location_name or "coords").lower()).strip("_")

        opt = WarehouseDatasetOption(
            candidate_id=f"{self.provider_key}:{loc_slug}:{start_yr}_{end_yr}",
            provider_key=self.provider_key,
            warehouse_name=self.warehouse_name,
            source_classification="official_api",
            qualification="direct_api_endpoint",
            publisher="Open-Meteo / Copernicus ERA5",
            license_info="CC BY 4.0 (Open-Meteo Archive API)",
            license_verification="explicit_api_license",
            title=f"Daily ERA5 Environmental Series — {geography.location_name} ({start_date} to {end_date})",
            description=f"Unaggregated daily ERA5 observations for {', '.join(var_labels)}.",
            variables_preview=["Date"] + var_labels,
            detected_format="json",
            format_support="structured_json_supported",
            source_url=url,
            coverage_start_year=start_yr,
            coverage_end_year=end_yr,
            coverage_note=f"Daily series at ({geography.latitude:.2f}, {geography.longitude:.2f}) from {start_date} to {end_date}.",
            metadata={"location": geography.location_name, "daily_vars": daily_params},
        )
        opt.ranking = DatasetRelevanceRanker.rank(req, geography, opt)
        return [opt], [], None

    def fetch_raw_bytes(self, option: WarehouseDatasetOption) -> tuple[bytes, str, str]:
        resp = _http_get_with_retry(option.source_url, timeout=25.0, max_attempts=4, base_delay=0.6)
        payload = resp.json()
        if "daily" not in payload or "time" not in payload["daily"]:
            raise ValueError("Open-Meteo API returned an invalid response lacking 'daily.time'.")
        slug = option.candidate_id.split(":")[1]
        return resp.content, f"openmeteo_{slug}_daily.json", "json"


class InstitutionalWebWarehouseProvider(WarehouseProvider):
    """Uses agent/tools/research_tools.py with strict qualification logging & content-verified download."""

    provider_key = "institutional_web"
    warehouse_name = "Institutional & Open Data Web Repositories"

    def _get_search_client(self):
        if hasattr(research_tools, "WebSearchTool"):
            return research_tools.WebSearchTool()
        if hasattr(research_tools, "TavilySearchTool"):
            return research_tools.TavilySearchTool()
        raise RuntimeError("Neither WebSearchTool nor TavilySearchTool found in agent.tools.research_tools.")

    def search(
        self,
        req: ResearchRequirements,
        geography: GeographyResolution,
        limit: int = 6,
    ) -> tuple[list[WarehouseDatasetOption], list[SourceQualificationLog], ProviderError | None]:
        logs: list[SourceQualificationLog] = []
        try:
            searcher = self._get_search_client()
            loc_suffix = f" {geography.location_name}" if geography.location_name and geography.status == "explicit_location" else ""
            hits = searcher.search(f"{req.raw_query}{loc_suffix} dataset CSV OR statistics table", max_results=limit)
        except Exception as exc:
            return [], logs, ProviderError(
                provider_key=self.provider_key,
                warehouse_name=self.warehouse_name,
                error_category="api_error",
                message=f"Web repository search error: {exc}",
            )

        options: list[WarehouseDatasetOption] = []
        for h in hits:
            url = str(h.get("url", "")).strip()
            title = str(h.get("title", "")).strip()
            snippet = str(h.get("content", "")).strip()
            if not url:
                continue

            src_class, qual, publisher, license_info, lic_verif, fmt, fmt_support, qlog = (
                SourceClassificationRegistry.evaluate(url, title, snippet)
            )
            logs.append(qlog)

            if qual == "rejected_non_dataset":
                continue

            url_digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
            opt = WarehouseDatasetOption(
                candidate_id=f"{self.provider_key}:{url_digest}",
                provider_key=self.provider_key,
                warehouse_name=publisher,
                source_classification=src_class,
                qualification=qual,
                publisher=publisher,
                license_info=license_info,
                license_verification=lic_verif,
                title=title or publisher,
                description=snippet[:240],
                detected_format=fmt,
                format_support=fmt_support,
                source_url=url,
                coverage_note=f"Qualification: {qual} | Format: {fmt.upper()}",
            )
            opt.ranking = DatasetRelevanceRanker.rank(req, geography, opt)
            options.append(opt)

        options.sort(key=lambda o: o.ranking.total_score if o.ranking else 0.0, reverse=True)
        return options, logs, None

    def fetch_raw_bytes(self, option: WarehouseDatasetOption) -> tuple[bytes, str, str]:
        if option.format_support in ("geospatial_unsupported", "scientific_binary_unsupported", "document_or_webpage_rejected"):
            raise ValueError(f"Unsupported format '{option.detected_format}' ({option.format_support}).")

        resp = _http_get_with_retry(
            option.source_url,
            timeout=25.0,
            follow_redirects=True,
            max_attempts=4,
            base_delay=0.6,
        )
        content_type = resp.headers.get("content-type", "").lower()

        parsed_path = Path(urlparse(option.source_url).path)
        orig_name = parsed_path.name or f"dataset_{option.candidate_id.split(':')[-1]}"

        fmt = option.detected_format
        if "text/csv" in content_type or orig_name.lower().endswith(".csv"):
            fmt = "csv"
        elif "spreadsheetml" in content_type or orig_name.lower().endswith((".xlsx", ".xls")):
            fmt = "excel"
        elif "application/json" in content_type or orig_name.lower().endswith(".json"):
            fmt = "json"
        elif "text/html" in content_type:
            if option.qualification == "direct_tabular_file":
                raise ValueError(
                    f"URL '{option.source_url}' claimed format '{option.detected_format}' but server returned text/html."
                )
            fmt = "html_table"
            if not orig_name.lower().endswith(".html"):
                orig_name = f"{orig_name}.html"

        return resp.content, orig_name, fmt


# ============================================================
# 8. MULTI-WAREHOUSE CONNECTOR (C01, C07–C10, C14, C15, C20–C23)
# ============================================================

class MultiWarehouseConnector:
    """Coordinates fault-isolated discovery, canonical deduplication, ranking, verification, and safe merging."""

    def __init__(self, providers: list[WarehouseProvider] | None = None):
        self._providers: dict[str, WarehouseProvider] = {}
        default_providers = providers or [
            WorldBankDynamicProvider(),
            OpenMeteoArchiveProvider(),
            InstitutionalWebWarehouseProvider(),
        ]
        for p in default_providers:
            self.register_provider(p)

    def register_provider(self, provider: WarehouseProvider) -> None:
        if not isinstance(provider, WarehouseProvider):
            raise TypeError("Provider must inherit from WarehouseProvider.")
        if provider.provider_key in self._providers:
            raise ValueError(f"Duplicate provider_key '{provider.provider_key}' is already registered.")
        self._providers[provider.provider_key] = provider

    @staticmethod
    def _canonicalize_url(url: str) -> str:
        """C15: Canonicalize URLs (lowercase host, strip tracking params, sort query params) for deduplication."""
        parsed = urlparse(url.strip())
        scheme = (parsed.scheme or "https").lower()
        host = (parsed.hostname or "").lower()
        port = f":{parsed.port}" if parsed.port else ""
        path = parsed.path.rstrip("/") or "/"
        filtered_qs = sorted(
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith(("utm_", "fbclid", "gclid"))
        )
        return urlunparse((scheme, f"{host}{port}", path, "", urlencode(filtered_qs), ""))

    def discover(
        self,
        topic: str,
        country_iso3: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> DiscoveryResponse:
        req = ResearchRequirementExtractor.parse(topic)
        geo = GeographyResolver.resolve(
            topic,
            explicit_iso3=country_iso3,
            explicit_lat=latitude,
            explicit_lon=longitude,
        )

        grouped: dict[str, list[WarehouseDatasetOption]] = {}
        all_ranked: list[WarehouseDatasetOption] = []
        qual_logs: list[SourceQualificationLog] = []
        provider_diags: list[ProviderExecutionDiagnostic] = []
        errors: list[ProviderError] = []

        seen_urls: set[str] = set()
        duplicates_removed = 0

        for provider in self._providers.values():
            t0 = time.perf_counter()
            try:
                options, logs, err = provider.search(req, geography=geo)
            except Exception as exc:
                dur = round(time.perf_counter() - t0, 4)
                unexp_err = ProviderError(
                    provider_key=provider.provider_key,
                    warehouse_name=provider.warehouse_name,
                    error_category="unexpected_provider_exception",
                    message=f"{type(exc).__name__}: {exc}",
                )
                errors.append(unexp_err)
                provider_diags.append(
                    ProviderExecutionDiagnostic(
                        provider_key=provider.provider_key,
                        warehouse_name=provider.warehouse_name,
                        status="failed",
                        duration_seconds=dur,
                        candidates_returned=0,
                        candidates_rejected=0,
                        error=unexp_err,
                    )
                )
                continue

            dur = round(time.perf_counter() - t0, 4)
            qual_logs.extend(logs)
            rejected_count = sum(1 for lg in logs if lg.decision == "rejected")

            if err is not None:
                errors.append(err)

            accepted_for_provider: list[WarehouseDatasetOption] = []
            for opt in options:
                canon_url = self._canonicalize_url(opt.source_url)
                if canon_url in seen_urls:
                    duplicates_removed += 1
                    continue
                seen_urls.add(canon_url)
                accepted_for_provider.append(opt)
                grouped.setdefault(opt.warehouse_name, []).append(opt)
                all_ranked.append(opt)

            status: Literal["success", "partial_or_warning", "failed", "skipped"] = (
                "partial_or_warning" if err else "success"
            )
            provider_diags.append(
                ProviderExecutionDiagnostic(
                    provider_key=provider.provider_key,
                    warehouse_name=provider.warehouse_name,
                    status=status,
                    duration_seconds=dur,
                    candidates_returned=len(accepted_for_provider),
                    candidates_rejected=rejected_count,
                    error=err,
                )
            )

        all_ranked.sort(key=lambda o: o.ranking.total_score if o.ranking else 0.0, reverse=True)
        for wh in grouped:
            grouped[wh].sort(key=lambda o: o.ranking.total_score if o.ranking else 0.0, reverse=True)

        top5 = all_ranked[:5]
        top5_mean = (
            round(sum((c.ranking.total_score if c.ranking else 0.0) for c in top5) / len(top5), 4)
            if top5
            else 0.0
        )
        total_evaluated = len(all_ranked) + sum(1 for lg in qual_logs if lg.decision == "rejected")
        qual_ratio = round(len(all_ranked) / total_evaluated, 4) if total_evaluated > 0 else 0.0

        return DiscoveryResponse(
            research_question=topic,
            requirements=req,
            geography=geo,
            grouped_warehouses=grouped,
            ranked_candidates=all_ranked,
            qualification_diagnostics=qual_logs,
            provider_diagnostics=provider_diags,
            provider_errors=errors,
            duplicates_removed=duplicates_removed,
            top5_mean_heuristic_score=top5_mean,
            qualified_candidate_ratio=qual_ratio,
        )

    def check_provider_health(self, probe_network: bool = False) -> dict[str, Any]:
        """Return operational readiness & availability diagnostics for all registered warehouse providers."""
        providers_report: list[dict[str, Any]] = []
        for key, provider in self._providers.items():
            entry: dict[str, Any] = {
                "provider_key": key,
                "warehouse_name": provider.warehouse_name,
                "registered": True,
                "status": "ready",
            }
            if key == WorldBankDynamicProvider.provider_key:
                disk_cache = WorldBankDynamicProvider._DISK_CACHE_PATH
                entry["catalog_memory_cached"] = WorldBankDynamicProvider._CATALOG_CACHE is not None
                entry["catalog_disk_cached"] = disk_cache.is_file()
                if probe_network:
                    t0 = time.perf_counter()
                    try:
                        resp = _http_get_with_retry(
                            "https://api.worldbank.org/v2/country/WLD/indicator/NY.GDP.MKTP.KD.ZG",
                            params={"format": "json", "per_page": 1},
                            timeout=8.0,
                            max_attempts=2,
                        )
                        entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                        entry["http_status"] = resp.status_code
                        entry["status"] = "healthy"
                    except Exception as exc:
                        entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                        entry["status"] = "degraded"
                        entry["error"] = f"{type(exc).__name__}: {exc}"
            elif key == OpenMeteoArchiveProvider.provider_key and probe_network:
                t0 = time.perf_counter()
                try:
                    resp = _http_get_with_retry(
                        "https://archive-api.open-meteo.com/v1/archive",
                        params={
                            "latitude": 6.45,
                            "longitude": 3.39,
                            "start_date": "2023-01-01",
                            "end_date": "2023-01-02",
                            "daily": "temperature_2m_mean",
                        },
                        timeout=8.0,
                        max_attempts=2,
                    )
                    entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                    entry["http_status"] = resp.status_code
                    entry["status"] = "healthy"
                except Exception as exc:
                    entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                    entry["status"] = "degraded"
                    entry["error"] = f"{type(exc).__name__}: {exc}"
            providers_report.append(entry)

        return {
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "provider_count": len(providers_report),
            "providers": providers_report,
        }

    def fetch_and_verify(self, option: WarehouseDatasetOption) -> VerifiedDatasetArtifact:
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        unique_nonce = uuid.uuid4().hex[:8]

        provider = self._providers.get(option.provider_key)
        if provider is None:
            return VerifiedDatasetArtifact(
                dataset_id=f"failed_{ts_tag}_{unique_nonce}",
                provider_key=option.provider_key,
                warehouse_name=option.warehouse_name,
                publisher=option.publisher,
                source_classification=option.source_classification,
                license_info=option.license_info,
                license_verification=option.license_verification,
                source_url=option.source_url,
                retrieved_at_utc=ts_tag,
                retrieval_status="retrieval_failed",
                checksum_status="not_applicable_failed_retrieval",
                source_identity_status="unverified_failed_retrieval",
                data_validation_status="not_validated",
                failure_reason=f"Unregistered provider '{option.provider_key}'.",
            )

        try:
            raw_bytes, orig_filename, canonical_fmt = provider.fetch_raw_bytes(option)
            if not raw_bytes:
                raise ValueError("Retrieved 0 bytes from remote endpoint.")
        except Exception as exc:
            return VerifiedDatasetArtifact(
                dataset_id=f"failed_{ts_tag}_{unique_nonce}",
                provider_key=option.provider_key,
                warehouse_name=option.warehouse_name,
                publisher=option.publisher,
                source_classification=option.source_classification,
                license_info=option.license_info,
                license_verification=option.license_verification,
                source_url=option.source_url,
                retrieved_at_utc=ts_tag,
                retrieval_status="retrieval_failed",
                checksum_status="not_applicable_failed_retrieval",
                source_identity_status="unverified_failed_retrieval",
                data_validation_status="not_validated",
                failure_reason=f"Retrieval error ({type(exc).__name__}): {exc}",
            )

        expected_sha256 = IntegrityVerifier.compute_sha256_bytes(raw_bytes)
        safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", orig_filename)
        raw_file_path = RAW_ARTIFACTS_DIR / f"{ts_tag}_{unique_nonce}_{safe_stem}"
        IntegrityVerifier.write_bytes_atomically(raw_file_path, raw_bytes)

        checksum_ok = IntegrityVerifier.verify_file_checksum(raw_file_path, expected_sha256)

        id_status: Literal[
            "tls_official_api_host",
            "tls_institutional_domain",
            "unverified_third_party_host",
            "unverified_failed_retrieval",
        ] = (
            "tls_official_api_host"
            if option.source_classification == "official_api"
            else (
                "tls_institutional_domain"
                if option.source_classification == "official_institutional_repository"
                else "unverified_third_party_host"
            )
        )

        try:
            df, env_meta, transformations, val_notes = DatasetParser.parse_and_validate(
                raw_file_path, canonical_fmt, option.metadata
            )
        except Exception as exc:
            return VerifiedDatasetArtifact(
                dataset_id=raw_file_path.stem,
                provider_key=option.provider_key,
                warehouse_name=option.warehouse_name,
                publisher=option.publisher,
                source_classification=option.source_classification,
                license_info=option.license_info,
                license_verification=option.license_verification,
                source_url=option.source_url,
                original_filename=orig_filename,
                original_format=canonical_fmt,
                raw_bytes_path=str(raw_file_path.relative_to(PROJECT_ROOT)),
                retrieved_at_utc=ts_tag,
                file_size_bytes=len(raw_bytes),
                sha256_checksum=expected_sha256,
                checksum_verified=checksum_ok,
                retrieval_status="retrieved_ok",
                checksum_status="sha256_verified_match" if checksum_ok else "sha256_mismatch",
                source_identity_status=id_status,
                data_validation_status="validation_failed",
                failure_reason=f"Parsing/validation error: {exc}",
            )

        processed_path = PROCESSED_TABLES_DIR / f"{raw_file_path.stem}_parsed.csv"
        df.to_csv(processed_path, index=False)

        missing_cells = int(df.isna().sum().sum())
        gap_count = 0
        if "Date" in df.columns:
            dt = pd.to_datetime(df["Date"], errors="coerce").dropna().sort_values()
            if len(dt) >= 2:
                expected_days = (dt.iloc[-1] - dt.iloc[0]).days + 1
                gap_count = max(0, int(expected_days - len(dt.unique())))

        return VerifiedDatasetArtifact(
            dataset_id=raw_file_path.stem,
            provider_key=option.provider_key,
            warehouse_name=option.warehouse_name,
            publisher=option.publisher,
            source_classification=option.source_classification,
            license_info=option.license_info,
            license_verification=option.license_verification,
            source_url=option.source_url,
            original_filename=orig_filename,
            original_format=canonical_fmt,
            raw_bytes_path=str(raw_file_path.relative_to(PROJECT_ROOT)),
            processed_table_path=str(processed_path.relative_to(PROJECT_ROOT)),
            retrieved_at_utc=ts_tag,
            file_size_bytes=len(raw_bytes),
            sha256_checksum=expected_sha256,
            checksum_verified=checksum_ok,
            retrieval_status="retrieved_ok",
            checksum_status="sha256_verified_match" if checksum_ok else "sha256_mismatch",
            source_identity_status=id_status,
            data_validation_status="validated_tabular_structure",
            validation_notes=val_notes,
            row_count=int(len(df)),
            column_count=int(len(df.columns)),
            columns=list(df.columns),
            column_dtypes={str(col): str(dtype) for col, dtype in df.dtypes.items()},
            missing_cell_count=missing_cells,
            temporal_gap_count=gap_count,
            data_coverage=option.coverage_note,
            environmental_metadata=env_meta,
            transformations=transformations,
        )

    def fetch_and_merge_indicators(self, options: list[WarehouseDatasetOption]) -> tuple[list[VerifiedDatasetArtifact], Path]:
        """C14: Cardinality-checked multi-indicator merging with non-overlapping period protection."""
        if not options:
            raise ValueError("Provide at least one dataset option to merge.")

        artifacts: list[VerifiedDatasetArtifact] = []
        merged_df: pd.DataFrame | None = None

        for opt in options:
            art = self.fetch_and_verify(opt)
            if art.retrieval_status != "retrieved_ok" or art.data_validation_status != "validated_tabular_structure":
                raise ValueError(f"Cannot merge failed artifact '{opt.title}': {art.failure_reason}")
            artifacts.append(art)
            part_df = pd.read_csv(PROJECT_ROOT / art.processed_table_path)
            if merged_df is None:
                merged_df = part_df
            else:
                join_keys = [k for k in ("Year", "Region", "Date") if k in merged_df.columns and k in part_df.columns]
                if not join_keys:
                    raise ValueError("Selected datasets do not share a common temporal key ('Year' or 'Date') for merging.")

                # C14: Guard against duplicate join keys causing Cartesian row explosion
                if merged_df.duplicated(subset=join_keys).any() or part_df.duplicated(subset=join_keys).any():
                    raise ValueError(
                        f"Cardinality guard: duplicate join keys {join_keys} detected when merging '{opt.title}'."
                    )

                overlap_count = len(
                    pd.merge(merged_df[join_keys], part_df[join_keys], on=join_keys, how="inner")
                )
                if overlap_count == 0:
                    raise ValueError(
                        f"Temporal alignment guard: '{opt.title}' shares 0 overlapping {join_keys} records with prior series."
                    )

                merged_df = pd.merge(merged_df, part_df, on=join_keys, how="outer").sort_values(join_keys[0]).reset_index(drop=True)

        assert merged_df is not None
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        merged_path = PROCESSED_TABLES_DIR / f"merged_multi_indicator_{ts_tag}_{uuid.uuid4().hex[:6]}.csv"
        merged_df.to_csv(merged_path, index=False)
        return artifacts, merged_path
