"""
DATA RESEARCH AND ANALYSIS AGENT
Enterprise Time-Series Data Quality & Validation Engine (agent/tools/data_quality.py)

Version: 2.0.0

Responsibilities:
1. Load raw tabular files safely and normalize/deduplicate column names.
2. Parse Year, Year+Month (full/abbreviated), Year+Quarter (2023 Q1), and Date columns.
3. Log invalid timestamp row indices and re-validate row thresholds post-cleaning.
4. Detect and coerce numeric columns, preserving detected units (%, currency),
   handling missing markers (.., -, NA, null), replacing +/-inf, and flagging constants.
5. Distinguish exact duplicate rows from panel-data repeated timestamps across entities.
6. Verify granularity (yearly, quarterly, monthly, daily), detect missing period gaps,
   flag frequency mismatches, detect structural breaks/partial periods, and score
   coverage against requested target years.
7. Prevent path traversal and output file collisions in data/processed/, emitting a
   comprehensive, reproducible DataQualityReport with structured severity messages.
"""

import calendar
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
PROCESSED_DATA_DIR = PROJECT_ROOT / "data" / "processed"
AUDITOR_VERSION = "2.0.0"

TIME_COLUMN_KEYWORDS = (
    "date",
    "year",
    "month",
    "quarter",
    "period",
    "time",
    "timestamp",
    "yr",
    "qtr",
    "dt",
)

ENTITY_COLUMN_HINTS = (
    "state",
    "country",
    "region",
    "market",
    "city",
    "lga",
    "zone",
    "sector",
    "product",
    "commodity",
    "item",
    "category",
    "entity",
    "iso",
    "code",
)

MISSING_TOKENS = {
    "",
    "na",
    "n/a",
    "nan",
    "none",
    "null",
    "nil",
    "..",
    "...",
    "-",
    "--",
    ".",
    "#n/a",
    "#na",
    "#value!",
    "missing",
}

MONTH_LOOKUP: dict[str, int] = {}
for m_idx in range(1, 13):
    MONTH_LOOKUP[str(m_idx)] = m_idx
    MONTH_LOOKUP[f"{m_idx:02d}"] = m_idx
    MONTH_LOOKUP[calendar.month_name[m_idx].lower()] = m_idx
    MONTH_LOOKUP[calendar.month_abbr[m_idx].lower()] = m_idx
MONTH_LOOKUP["sept"] = 9


# ============================================================
# 1. STRUCTURED AUDIT & QUALITY REPORT SCHEMAS
# ============================================================

class AuditMessage(BaseModel):
    """Structured diagnostic message with explicit severity level."""

    level: Literal["info", "warning", "critical"]
    code: str
    message: str


class ColumnAudit(BaseModel):
    """Detailed per-column quality, unit, and numeric conversion audit."""

    column_name: str
    original_name: str
    inferred_role: Literal[
        "timestamp",
        "year",
        "quarter",
        "month",
        "numeric_variable",
        "entity_identifier",
        "categorical_or_text",
    ]
    detected_unit: str = "none"
    non_null_count: int
    missing_count: int
    missing_pct: float
    conversion_failures: int = 0
    infinite_values_replaced: int = 0
    is_constant: bool = False
    sample_values: list[str] = Field(default_factory=list)


class DataQualityReport(BaseModel):
    """Comprehensive audit artifact produced by DataQualityAuditor."""

    auditor_version: str = AUDITOR_VERSION
    audited_at_utc: str
    passed: bool = Field(..., description="Structural validity: valid timestamps + >=1 numeric series")
    analysis_ready: bool = Field(
        default=False,
        description="Suitability for statistical modeling (sufficient observations, non-constant series, acceptable missingness)",
    )
    source_file_path: str
    original_filename: str
    cleaned_file_path: str | None = None
    temporal_verification_status: Literal["verified", "rejected_no_time_dimension", "rejected_insufficient_data"]

    # Temporal metadata
    detected_time_columns: list[str] = Field(default_factory=list)
    verified_granularity: Literal["yearly", "quarterly", "monthly", "daily", "irregular", "unknown"] = "unknown"
    expected_granularity: str | None = None
    frequency_consistent: bool = True
    verified_start_date: str | None = None
    verified_end_date: str | None = None
    requested_coverage_pct: float | None = None
    partial_periods_detected: list[str] = Field(default_factory=list)

    # Row, timestamp, and panel diagnostics
    initial_row_count: int = 0
    verified_row_count: int = 0
    unique_timestamps_count: int = 0
    invalid_timestamp_count: int = 0
    invalid_timestamp_rows: list[int] = Field(default_factory=list)
    exact_duplicate_rows_count: int = 0
    duplicate_timestamps_found: int = 0
    temporal_gaps_detected: int = 0

    # Panel & entity diagnostics
    is_panel_data: bool = False
    entity_columns: list[str] = Field(default_factory=list)
    entity_count: int = 1

    # Variable & quality diagnostics
    numeric_variables: list[str] = Field(default_factory=list)
    usable_numeric_variables: list[str] = Field(default_factory=list)
    constant_variables: list[str] = Field(default_factory=list)
    overall_missing_pct: float = 0.0
    source_metadata: dict = Field(default_factory=dict)

    column_audits: list[ColumnAudit] = Field(default_factory=list)
    audit_trail: list[str] = Field(default_factory=list)
    messages: list[AuditMessage] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    rejection_reason: str | None = None


# ============================================================
# 2. DATA QUALITY AUDITOR ENGINE
# ============================================================

class DataQualityAuditor:
    """Validates temporal integrity, cleans variables, and prepares time-series tables."""

    def __init__(
        self,
        processed_dir: Path = PROCESSED_DATA_DIR,
        min_valid_rows: int = 4,
        max_missing_pct_for_readiness: float = 40.0,
    ):
        self.processed_dir = Path(processed_dir)
        self.processed_dir.mkdir(parents=True, exist_ok=True)
        self.min_valid_rows = min_valid_rows
        self.max_missing_pct_for_readiness = max_missing_pct_for_readiness

    @staticmethod
    def _sanitize_stem(raw_stem: str) -> str:
        """Prevent path traversal and unsafe filesystem characters."""
        base = Path(raw_stem).name
        cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", base).strip("._-")
        return (cleaned or "dataset")[:80]

    def _resolve_non_colliding_output_path(self, safe_stem: str) -> Path:
        """Prevent silently overwriting an existing cleaned dataset file."""
        candidate = self.processed_dir / f"{safe_stem}_clean.csv"
        if not candidate.exists():
            return candidate

        version = 2
        while True:
            versioned = self.processed_dir / f"{safe_stem}_clean_v{version}.csv"
            if not versioned.exists():
                return versioned
            version += 1

    @staticmethod
    def _load_dataframe(file_path: Path) -> pd.DataFrame:
        """Load CSV, TSV, Excel, or JSON safely with encoding fallback."""
        if not file_path.is_file():
            raise FileNotFoundError(f"Dataset file not found: {file_path}")

        suffix = file_path.suffix.lower()
        if suffix == ".csv":
            try:
                return pd.read_csv(file_path, keep_default_na=False)
            except UnicodeDecodeError:
                return pd.read_csv(file_path, encoding="latin-1", keep_default_na=False)
        if suffix == ".tsv":
            try:
                return pd.read_csv(file_path, sep="\t", keep_default_na=False)
            except UnicodeDecodeError:
                return pd.read_csv(file_path, sep="\t", encoding="latin-1", keep_default_na=False)
        if suffix in (".xlsx", ".xls"):
            return pd.read_excel(file_path)
        if suffix == ".json":
            return pd.read_json(file_path)

        raise ValueError(f"Unsupported file format '{suffix}'. Expected CSV, TSV, XLSX, XLS, or JSON.")

    @staticmethod
    def _normalize_columns(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, str], list[str]]:
        """Normalize whitespace and deduplicate colliding column names (including pandas .1 suffixes)."""
        seen: dict[str, int] = {}
        new_cols: list[str] = []
        orig_map: dict[str, str] = {}
        notes: list[str] = []

        for raw_col in df.columns:
            orig_str = str(raw_col)
            cleaned = re.sub(r"\s+", " ", orig_str).strip() or "unnamed_column"

            # Strip pandas read_csv duplicate suffix (e.g., 'Price.1' -> 'Price') if base was already seen
            mangled_match = re.fullmatch(r"(.+)\.(\d+)", cleaned)
            if mangled_match and mangled_match.group(1).lower() in seen:
                base = mangled_match.group(1)
            else:
                base = cleaned

            key_lower = base.lower()
            if key_lower not in seen:
                seen[key_lower] = 1
                final_name = base
            else:
                seen[key_lower] += 1
                final_name = f"{base}_{seen[key_lower]}"
                notes.append(f"Normalized duplicate column '{orig_str}' -> '{final_name}'.")

            new_cols.append(final_name)
            orig_map[final_name] = orig_str

        df = df.copy()
        df.columns = new_cols
        return df, orig_map, notes

    @staticmethod
    def _normalize_missing_tokens(series: pd.Series) -> pd.Series:
        """Convert standardized missing string tokens into np.nan."""
        if pd.api.types.is_numeric_dtype(series):
            return series
        return series.apply(
            lambda v: np.nan
            if pd.isna(v) or str(v).strip().lower() in MISSING_TOKENS
            else str(v).strip()
        )

    @staticmethod
    def _detect_unit(sample_values: pd.Series, col_name: str) -> str:
        """Infer measurement unit from raw string tokens or column header."""
        non_null = sample_values.dropna().astype(str)
        col_low = col_name.lower()

        if non_null.str.contains("%").mean() > 0.2 or any(k in col_low for k in ("pct", "percent", "rate", "%")):
            return "percentage"
        if non_null.str.contains("₦").mean() > 0.1 or "ngn" in col_low or "naira" in col_low:
            return "currency_NGN"
        if non_null.str.contains(r"\$").mean() > 0.1 or "usd" in col_low:
            return "currency_USD"
        if non_null.str.contains("€").mean() > 0.1 or "eur" in col_low:
            return "currency_EUR"
        if non_null.str.contains("£").mean() > 0.1 or "gbp" in col_low:
            return "currency_GBP"
        if "index" in col_low or "cpi" in col_low:
            return "index"
        return "numeric"

    @classmethod
    def _clean_numeric_series(cls, series: pd.Series, col_name: str) -> tuple[pd.Series, str, int, int]:
        """
        Coerce raw series into finite floats.
        Returns (cleaned_series, detected_unit, conversion_failures, inf_replaced_count).
        """
        unit = cls._detect_unit(series, col_name)
        normalized = cls._normalize_missing_tokens(series)
        pre_existing_nulls = int(normalized.isna().sum())

        if pd.api.types.is_numeric_dtype(normalized):
            numeric = pd.to_numeric(normalized, errors="coerce")
        else:
            stripped = (
                normalized.dropna()
                .astype(str)
                .str.replace(r"[,%$₦£€\s]", "", regex=True)
            )
            numeric = pd.to_numeric(stripped, errors="coerce").reindex(series.index)

        # Detect and sanitize +/- inf
        inf_mask = np.isinf(numeric.fillna(0.0))
        inf_count = int(inf_mask.sum())
        if inf_count > 0:
            numeric = numeric.mask(inf_mask, np.nan)

        post_nulls = int(numeric.isna().sum())
        conversion_failures = max(0, post_nulls - pre_existing_nulls - inf_count)
        return numeric.astype(float), unit, conversion_failures, inf_count

    @staticmethod
    def _parse_month_value(val: object) -> int | None:
        """Normalize month numbers (1..12) or full/abbreviated month names (January, Jan, JAN)."""
        if pd.isna(val):
            return None
        token = str(val).strip().lower().rstrip(".")
        if token in MONTH_LOOKUP:
            return MONTH_LOOKUP[token]
        # Handle 'M01', 'M1'
        m_match = re.fullmatch(r"m0?([1-9]|1[0-2])", token)
        if m_match:
            return int(m_match.group(1))
        return None

    @staticmethod
    def _parse_quarter_value(val: object) -> int | None:
        """Normalize quarter representations (1..4, Q1..Q4, 1st Quarter)."""
        if pd.isna(val):
            return None
        token = str(val).strip().lower()
        q_match = re.search(r"(?:q|quarter\s*)([1-4])\b|\b([1-4])(?:st|nd|rd|th)?\s*(?:q|qtr|quarter)?\b", token)
        if q_match:
            return int(q_match.group(1) or q_match.group(2))
        return None

    @staticmethod
    def _parse_year_quarter_string(val: object) -> pd.Timestamp | None:
        """Parse combined strings like '2023 Q1', '2023-Q2', 'Q3 2023', '2023Q4'."""
        if pd.isna(val):
            return None
        token = str(val).strip()
        m1 = re.fullmatch(r"(19\d{2}|20\d{2})[\s\-_/]*[qQ]([1-4])", token)
        if m1:
            yr, q = int(m1.group(1)), int(m1.group(2))
            return pd.Timestamp(year=yr, month=(q - 1) * 3 + 1, day=1)

        m2 = re.fullmatch(r"[qQ]([1-4])[\s\-_/]*(19\d{2}|20\d{2})", token)
        if m2:
            q, yr = int(m2.group(1)), int(m2.group(2))
            return pd.Timestamp(year=yr, month=(q - 1) * 3 + 1, day=1)
        return None

    @staticmethod
    def _try_parse_year_column(series: pd.Series) -> pd.Series | None:
        """Parse 4-digit integer years (1900..2035) into January 1st timestamps."""
        numeric = pd.to_numeric(series, errors="coerce")
        valid = numeric.dropna()
        if len(valid) < 3:
            return None

        if ((valid >= 1900) & (valid <= 2035) & (valid % 1 == 0)).mean() >= 0.85:
            return pd.to_datetime(
                valid.astype(int).astype(str) + "-01-01",
                format="%Y-%m-%d",
                errors="coerce",
            ).reindex(series.index)
        return None

    def _try_parse_datetime_column(self, series: pd.Series) -> tuple[pd.Series | None, str | None, list[str]]:
        """
        Parse general date/quarter/month-year strings with ambiguity checks.
        Returns (parsed_series, detected_granularity_hint, warnings).
        """
        notes: list[str] = []
        non_null = series.dropna().astype(str).str.strip()
        if len(non_null) < 3:
            return None, None, notes

        # 1. Check Year-Quarter combined strings ('2023 Q1', '2023-Q2')
        yq_parsed = series.apply(self._parse_year_quarter_string)
        if yq_parsed.notna().mean() >= 0.80:
            return yq_parsed, "quarterly", notes

        # Reject plain numbers unless 4-digit years
        if non_null.str.fullmatch(r"\d+(\.\d+)?").mean() > 0.8:
            return None, None, notes

        # 2. Check ambiguous slash dates like 03/04/2023 where both parts <= 12
        slash_matches = non_null.str.extract(r"^(\d{1,2})/(\d{1,2})/(\d{4})$").dropna()
        if len(slash_matches) >= 3:
            first_part = pd.to_numeric(slash_matches[0], errors="coerce")
            second_part = pd.to_numeric(slash_matches[1], errors="coerce")
            if (first_part > 12).any():
                parsed = pd.to_datetime(series, format="%d/%m/%Y", errors="coerce")
                notes.append("Parsed slash dates using explicit DD/MM/YYYY format.")
                return parsed, None, notes
            if (second_part > 12).any():
                parsed = pd.to_datetime(series, format="%m/%d/%Y", errors="coerce")
                notes.append("Parsed slash dates using explicit MM/DD/YYYY format.")
                return parsed, None, notes
            parsed = pd.to_datetime(series, format="%Y-%m-%d", errors="coerce")
            if parsed.notna().mean() < 0.80:
                parsed = pd.to_datetime(series, dayfirst=False, errors="coerce", format="mixed")
                notes.append(
                    "Ambiguous slash dates detected (e.g., 03/04/2023); defaulted to MM/DD/YYYY."
                )
            return parsed, None, notes

        # 3. Standard mixed datetime parsing (ISO YYYY-MM-DD, 'Jan 2023', '2023-01', etc.)
        parsed = pd.to_datetime(series, errors="coerce", format="mixed")
        if parsed.notna().mean() >= 0.80:
            return parsed, None, notes

        return None, None, notes

    def _extract_timestamps(self, df: pd.DataFrame) -> tuple[pd.Series | None, list[str], str | None, list[str]]:
        """
        Identify and parse temporal columns into a unified pandas Series of Timestamps.
        Supports:
          - Year + Quarter columns (e.g., Year=2023, Quarter='Q1')
          - Year + Month columns (e.g., Year=2023, Month='January' or 'Jan' or 1)
          - Combined Year-Quarter or Date/Timestamp columns
          - Standalone Year column
        """
        cols_lower = {col: str(col).strip().lower() for col in df.columns}
        notes: list[str] = []

        year_cols = [c for c, low in cols_lower.items() if low in ("year", "yr")]
        quarter_cols = [c for c, low in cols_lower.items() if low in ("quarter", "qtr")]
        month_cols = [c for c, low in cols_lower.items() if low in ("month", "mo", "mth")]

        # Case 1: Year + Quarter
        if year_cols and quarter_cols:
            y_col, q_col = year_cols[0], quarter_cols[0]
            years = pd.to_numeric(df[y_col], errors="coerce")
            quarters = df[q_col].apply(self._parse_quarter_value)
            ts_list = []
            for y, q in zip(years, quarters):
                if pd.notna(y) and pd.notna(q) and 1900 <= int(y) <= 2035:
                    ts_list.append(pd.Timestamp(year=int(y), month=(int(q) - 1) * 3 + 1, day=1))
                else:
                    ts_list.append(pd.NaT)
            parsed = pd.Series(ts_list, index=df.index)
            if parsed.notna().mean() >= 0.75:
                return parsed, [y_col, q_col], "quarterly", notes

        # Case 2: Year + Month (handles full names, abbreviations, uppercase, integers)
        if year_cols and month_cols:
            y_col, m_col = year_cols[0], month_cols[0]
            years = pd.to_numeric(df[y_col], errors="coerce")
            months = df[m_col].apply(self._parse_month_value)
            ts_list = []
            for y, m in zip(years, months):
                if pd.notna(y) and pd.notna(m) and 1900 <= int(y) <= 2035:
                    ts_list.append(pd.Timestamp(year=int(y), month=int(m), day=1))
                else:
                    ts_list.append(pd.NaT)
            parsed = pd.Series(ts_list, index=df.index)
            if parsed.notna().mean() >= 0.75:
                return parsed, [y_col, m_col], "monthly", notes

        # Case 3: Scan date/period/quarter/year columns in priority order
        prioritized_cols = sorted(
            df.columns,
            key=lambda c: any(kw in cols_lower[c] for kw in TIME_COLUMN_KEYWORDS),
            reverse=True,
        )

        for col in prioritized_cols:
            low_name = cols_lower[col]
            if low_name in ("year", "yr"):
                yr_parsed = self._try_parse_year_column(df[col])
                if yr_parsed is not None and yr_parsed.notna().mean() >= 0.75:
                    return yr_parsed, [col], "yearly", notes

            dt_parsed, gran_hint, dt_notes = self._try_parse_datetime_column(df[col])
            if dt_parsed is not None:
                notes.extend(dt_notes)
                return dt_parsed, [col], gran_hint, notes

            if any(kw in low_name for kw in TIME_COLUMN_KEYWORDS):
                yr_parsed = self._try_parse_year_column(df[col])
                if yr_parsed is not None and yr_parsed.notna().mean() >= 0.75:
                    return yr_parsed, [col], "yearly", notes

        return None, [], None, notes

    @staticmethod
    def _infer_granularity(
        timestamps: pd.Series,
        hinted: str | None = None,
    ) -> Literal["yearly", "quarterly", "monthly", "daily", "irregular", "unknown"]:
        """Infer frequency using both structural hints and observed minimum/median intervals."""
        if hinted in ("yearly", "quarterly", "monthly", "daily"):
            return hinted  # type: ignore[return-value]

        unique_sorted = timestamps.dropna().drop_duplicates().sort_values()
        if len(unique_sorted) < 2:
            return "unknown"

        diffs = unique_sorted.diff().dropna().dt.days
        median_days = diffs.median()
        min_days = diffs.min()

        # Use median interval, with min_days awareness when gaps inflate median
        ref_days = min_days if (1 <= min_days <= 32 and median_days > 65) else median_days

        if pd.isna(ref_days):
            return "unknown"
        if 350 <= ref_days <= 380:
            return "yearly"
        if 80 <= ref_days <= 100:
            return "quarterly"
        if 27 <= ref_days <= 32:
            return "monthly"
        if 1 <= ref_days <= 3:
            return "daily"
        return "irregular"

    @staticmethod
    def _count_temporal_gaps(timestamps: pd.Series, granularity: str) -> int:
        """Count missing periods between start and end timestamps for yearly, quarterly, monthly, and daily series."""
        unique_sorted = timestamps.dropna().drop_duplicates().sort_values()
        if len(unique_sorted) < 2:
            return 0

        start, end = unique_sorted.iloc[0], unique_sorted.iloc[-1]
        if granularity == "yearly":
            expected = (end.year - start.year) + 1
            return max(0, expected - len(unique_sorted))
        if granularity == "quarterly":
            start_q = (start.year * 4) + ((start.month - 1) // 3)
            end_q = (end.year * 4) + ((end.month - 1) // 3)
            expected = (end_q - start_q) + 1
            return max(0, expected - len(unique_sorted))
        if granularity == "monthly":
            expected = (end.year - start.year) * 12 + (end.month - start.month) + 1
            return max(0, expected - len(unique_sorted))
        if granularity == "daily":
            expected = (end - start).days + 1
            return max(0, expected - len(unique_sorted))
        return 0

    @staticmethod
    def _detect_partial_periods(timestamps: pd.Series, granularity: str) -> list[str]:
        """Identify incomplete years or quarters at boundaries of sub-annual series."""
        unique_sorted = timestamps.dropna().drop_duplicates().sort_values()
        if len(unique_sorted) < 2:
            return []

        partials: list[str] = []
        if granularity == "monthly":
            year_counts = unique_sorted.dt.year.value_counts().sort_index()
            for yr, count in year_counts.items():
                if count < 12:
                    partials.append(f"Year {yr} has {count}/12 months")
        elif granularity == "quarterly":
            year_counts = unique_sorted.dt.year.value_counts().sort_index()
            for yr, count in year_counts.items():
                if count < 4:
                    partials.append(f"Year {yr} has {count}/4 quarters")
        return partials

    @staticmethod
    def _compute_requested_coverage(
        timestamps: pd.Series,
        start_year: int | None,
        end_year: int | None,
    ) -> float | None:
        """Calculate percentage of requested [start_year, end_year] covered by observed years."""
        if start_year is None and end_year is None:
            return None

        observed_years = set(timestamps.dropna().dt.year.unique().tolist())
        if not observed_years:
            return 0.0

        req_start = start_year if start_year is not None else min(observed_years)
        req_end = end_year if end_year is not None else max(observed_years)
        if req_end < req_start:
            return None

        target_years = set(range(req_start, req_end + 1))
        covered = len(observed_years.intersection(target_years))
        return round((covered / len(target_years)) * 100.0, 2)

    def audit_and_clean(
        self,
        file_path: str | Path,
        output_stem: str | None = None,
        expected_granularity: str | None = None,
        target_start_year: int | None = None,
        target_end_year: int | None = None,
        source_metadata: dict | None = None,
    ) -> DataQualityReport:
        """
        Execute comprehensive quality audit, clean numeric and temporal columns,
        verify panel structure, and export standardized CSV to data/processed/.
        """
        audited_at = datetime.now(timezone.utc).isoformat()
        path = Path(file_path)
        if not path.is_absolute():
            path = PROJECT_ROOT / path

        rel_source = str(path.relative_to(PROJECT_ROOT)) if path.is_relative_to(PROJECT_ROOT) else str(path)
        messages: list[AuditMessage] = []
        audit_trail: list[str] = []

        def add_msg(level: Literal["info", "warning", "critical"], code: str, text: str) -> None:
            messages.append(AuditMessage(level=level, code=code, message=text))

        raw_df = self._load_dataframe(path)
        initial_rows = int(len(raw_df))
        audit_trail.append(f"Loaded '{path.name}' with {initial_rows} rows and {len(raw_df.columns)} columns.")

        # Normalize column names
        df, orig_col_map, col_notes = self._normalize_columns(raw_df)
        for note in col_notes:
            audit_trail.append(note)
            add_msg("warning", "DUPLICATE_COLUMN_NORMALIZED", note)

        # Normalize missing tokens across object columns before dropping empty rows
        for col in df.columns:
            df[col] = self._normalize_missing_tokens(df[col])

        df = df.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
        if len(df) < initial_rows:
            dropped_empty = initial_rows - len(df)
            audit_trail.append(f"Removed {dropped_empty} completely empty row(s).")

        if len(df) < self.min_valid_rows:
            reason = f"Dataset has only {len(df)} non-empty rows (minimum required: {self.min_valid_rows})."
            add_msg("critical", "INSUFFICIENT_ROWS", reason)
            return DataQualityReport(
                audited_at_utc=audited_at,
                passed=False,
                analysis_ready=False,
                source_file_path=rel_source,
                original_filename=path.name,
                temporal_verification_status="rejected_insufficient_data",
                initial_row_count=initial_rows,
                verified_row_count=len(df),
                source_metadata=source_metadata or {},
                audit_trail=audit_trail,
                messages=messages,
                warnings=[m.message for m in messages if m.level != "info"],
                rejection_reason=reason,
            )

        # Step 1: Parse & verify temporal dimension
        timestamps, time_cols, hinted_gran, ts_notes = self._extract_timestamps(df)
        for note in ts_notes:
            audit_trail.append(note)
            add_msg("warning", "DATE_FORMAT_ASSUMPTION", note)

        if timestamps is None or timestamps.notna().sum() == 0:
            reason = (
                "No verifiable Year, Quarter, Month, or Date timestamp column was found. "
                "Undated static tables are rejected by system policy."
            )
            add_msg("critical", "NO_TIME_DIMENSION", reason)
            return DataQualityReport(
                audited_at_utc=audited_at,
                passed=False,
                analysis_ready=False,
                source_file_path=rel_source,
                original_filename=path.name,
                temporal_verification_status="rejected_no_time_dimension",
                initial_row_count=initial_rows,
                verified_row_count=len(df),
                source_metadata=source_metadata or {},
                audit_trail=audit_trail,
                messages=messages,
                warnings=[m.message for m in messages if m.level != "info"],
                rejection_reason=reason,
            )

        # Track and drop invalid timestamp rows
        invalid_mask = timestamps.isna()
        invalid_count = int(invalid_mask.sum())
        invalid_row_indices = df.index[invalid_mask].tolist()

        if invalid_count > 0:
            msg = f"Dropped {invalid_count} row(s) with unparseable timestamps (row indices: {invalid_row_indices[:10]})."
            audit_trail.append(msg)
            add_msg("warning", "INVALID_TIMESTAMPS_DROPPED", msg)
            df = df.loc[~invalid_mask].copy().reset_index(drop=True)
            timestamps = timestamps.loc[~invalid_mask].copy().reset_index(drop=True)

        # Re-validate minimum row count AFTER dropping invalid timestamps
        if len(df) < self.min_valid_rows:
            reason = (
                f"Only {len(df)} valid timestamped rows remain after cleaning "
                f"(minimum required: {self.min_valid_rows})."
            )
            add_msg("critical", "INSUFFICIENT_VALID_TIMESTAMPS", reason)
            return DataQualityReport(
                audited_at_utc=audited_at,
                passed=False,
                analysis_ready=False,
                source_file_path=rel_source,
                original_filename=path.name,
                temporal_verification_status="rejected_insufficient_data",
                detected_time_columns=time_cols,
                initial_row_count=initial_rows,
                verified_row_count=len(df),
                invalid_timestamp_count=invalid_count,
                invalid_timestamp_rows=invalid_row_indices[:50],
                source_metadata=source_metadata or {},
                audit_trail=audit_trail,
                messages=messages,
                warnings=[m.message for m in messages if m.level != "info"],
                rejection_reason=reason,
            )

        # Step 2: Audit and coerce numeric variable columns & identify entity columns
        numeric_vars: list[str] = []
        usable_numeric_vars: list[str] = []
        constant_vars: list[str] = []
        entity_cols: list[str] = []
        col_audits: list[ColumnAudit] = []

        for col in df.columns:
            orig_name = orig_col_map.get(col, col)
            if col in time_cols:
                low_c = col.lower()
                role: Literal[
                    "timestamp", "year", "quarter", "month", "numeric_variable", "entity_identifier", "categorical_or_text"
                ] = (
                    "year"
                    if low_c in ("year", "yr")
                    else ("quarter" if low_c in ("quarter", "qtr") else ("month" if low_c in ("month", "mo", "mth") else "timestamp"))
                )
                miss = int(df[col].isna().sum())
                col_audits.append(
                    ColumnAudit(
                        column_name=col,
                        original_name=orig_name,
                        inferred_role=role,
                        non_null_count=int(df[col].notna().sum()),
                        missing_count=miss,
                        missing_pct=round((miss / len(df)) * 100, 2),
                        sample_values=[str(v) for v in df[col].dropna().head(3).tolist()],
                    )
                )
                continue

            coerced, unit, conv_failures, inf_count = self._clean_numeric_series(df[col], col)
            valid_count = int(coerced.notna().sum())
            valid_ratio = valid_count / len(df)

            if inf_count > 0:
                inf_msg = f"Replaced {inf_count} infinite value(s) (+/-inf) with NaN in column '{col}'."
                audit_trail.append(inf_msg)
                add_msg("warning", "INFINITE_VALUES_SANITIZED", inf_msg)

            if valid_ratio >= 0.50 and valid_count >= self.min_valid_rows:
                df[col] = coerced
                numeric_vars.append(col)
                miss = int(coerced.isna().sum())
                is_const = coerced.dropna().nunique() <= 1

                if is_const:
                    constant_vars.append(col)
                    const_msg = f"Variable '{col}' has zero variance (constant value)."
                    audit_trail.append(const_msg)
                    add_msg("warning", "CONSTANT_VARIABLE", const_msg)
                else:
                    usable_numeric_vars.append(col)

                if conv_failures > 0:
                    cf_msg = f"Column '{col}' had {conv_failures} non-numeric token(s) coerced to NaN."
                    audit_trail.append(cf_msg)
                    add_msg("warning", "NUMERIC_CONVERSION_FAILURES", cf_msg)

                col_audits.append(
                    ColumnAudit(
                        column_name=col,
                        original_name=orig_name,
                        inferred_role="numeric_variable",
                        detected_unit=unit,
                        non_null_count=valid_count,
                        missing_count=miss,
                        missing_pct=round((miss / len(df)) * 100, 2),
                        conversion_failures=conv_failures,
                        infinite_values_replaced=inf_count,
                        is_constant=is_const,
                        sample_values=[str(v) for v in coerced.dropna().head(3).tolist()],
                    )
                )
            else:
                miss = int(df[col].isna().sum())
                is_entity_hint = any(hint in col.lower() for hint in ENTITY_COLUMN_HINTS)
                nunique = int(df[col].dropna().nunique())
                role_text: Literal["entity_identifier", "categorical_or_text"] = (
                    "entity_identifier" if (is_entity_hint and 1 <= nunique < len(df)) else "categorical_or_text"
                )
                if role_text == "entity_identifier":
                    entity_cols.append(col)

                col_audits.append(
                    ColumnAudit(
                        column_name=col,
                        original_name=orig_name,
                        inferred_role=role_text,
                        non_null_count=int(df[col].notna().sum()),
                        missing_count=miss,
                        missing_pct=round((miss / len(df)) * 100, 2),
                        conversion_failures=conv_failures,
                        infinite_values_replaced=inf_count,
                        sample_values=[str(v) for v in df[col].dropna().head(3).tolist()],
                    )
                )

        if not numeric_vars:
            reason = (
                f"Timestamps were verified, but no numeric variable column retained at least "
                f"{self.min_valid_rows} valid finite observations."
            )
            add_msg("critical", "NO_VALID_NUMERIC_VARIABLES", reason)
            return DataQualityReport(
                audited_at_utc=audited_at,
                passed=False,
                analysis_ready=False,
                source_file_path=rel_source,
                original_filename=path.name,
                temporal_verification_status="rejected_insufficient_data",
                detected_time_columns=time_cols,
                initial_row_count=initial_rows,
                verified_row_count=len(df),
                invalid_timestamp_count=invalid_count,
                invalid_timestamp_rows=invalid_row_indices[:50],
                column_audits=col_audits,
                source_metadata=source_metadata or {},
                audit_trail=audit_trail,
                messages=messages,
                warnings=[m.message for m in messages if m.level != "info"],
                rejection_reason=reason,
            )

        # Step 3: Chronological sorting, duplicate row vs panel timestamp analysis
        df["_parsed_timestamp"] = timestamps
        exact_dups = int(df.duplicated().sum())
        if exact_dups > 0:
            dup_row_msg = f"Found {exact_dups} exact duplicate row(s) across all columns."
            audit_trail.append(dup_row_msg)
            add_msg("warning", "EXACT_DUPLICATE_ROWS", dup_row_msg)

        sort_cols = ["_parsed_timestamp"] + entity_cols
        df = df.sort_values(by=sort_cols, ascending=True).reset_index(drop=True)
        audit_trail.append(f"Sorted dataset chronologically by {sort_cols}.")

        unique_ts_count = int(df["_parsed_timestamp"].nunique())
        dup_ts_count = int(df["_parsed_timestamp"].duplicated().sum())

        is_panel = False
        entity_count = 1
        if dup_ts_count > 0:
            if entity_cols:
                is_panel = True
                entity_count = int(df.groupby(entity_cols, dropna=False).ngroups)
                panel_msg = (
                    f"Panel dataset recognized across {entity_count} entit(y/ies) "
                    f"(columns: {entity_cols}); preserved {dup_ts_count} shared timestamp entries."
                )
                audit_trail.append(panel_msg)
                add_msg("info", "PANEL_DATA_DETECTED", panel_msg)
            else:
                dup_ts_msg = (
                    f"Detected {dup_ts_count} duplicate timestamp(s) without an explicit entity column."
                )
                audit_trail.append(dup_ts_msg)
                add_msg("warning", "DUPLICATE_TIMESTAMPS", dup_ts_msg)

        # Step 4: Frequency consistency, gaps, partial periods, and target coverage
        granularity = self._infer_granularity(df["_parsed_timestamp"], hinted=hinted_gran)
        freq_consistent = True
        if expected_granularity and expected_granularity not in ("auto", "unknown"):
            if granularity != expected_granularity:
                freq_consistent = False
                freq_msg = (
                    f"Frequency mismatch: expected '{expected_granularity}' granularity, "
                    f"but observed '{granularity}' timestamps."
                )
                audit_trail.append(freq_msg)
                add_msg("warning", "FREQUENCY_MISMATCH", freq_msg)

        gaps = self._count_temporal_gaps(df["_parsed_timestamp"], granularity)
        if gaps > 0:
            gap_msg = f"Detected {gaps} missing {granularity} period(s) between start and end dates."
            audit_trail.append(gap_msg)
            add_msg("warning", "TEMPORAL_GAPS", gap_msg)

        partials = self._detect_partial_periods(df["_parsed_timestamp"], granularity)
        for p_note in partials:
            audit_trail.append(f"Partial period: {p_note}.")
            add_msg("info", "PARTIAL_PERIOD", p_note)

        coverage_pct = self._compute_requested_coverage(
            df["_parsed_timestamp"],
            target_start_year,
            target_end_year,
        )

        # Step 5: Insert unified ISO timestamp column and export without overwriting existing files
        df.insert(0, "timestamp_iso", df["_parsed_timestamp"].dt.strftime("%Y-%m-%d"))
        df = df.drop(columns=["_parsed_timestamp"])

        overall_missing = round(float(df[numeric_vars].isna().mean().mean() * 100), 2)
        analysis_ready = (
            len(usable_numeric_vars) >= 1
            and overall_missing <= self.max_missing_pct_for_readiness
        )

        if not analysis_ready:
            add_msg(
                "warning",
                "LIMITED_STATISTICAL_READINESS",
                "Dataset passed structural timestamp validation, but has only constant variables or high missingness.",
            )

        safe_stem = self._sanitize_stem(output_stem if output_stem else path.stem)
        clean_path = self._resolve_non_colliding_output_path(safe_stem)
        df.to_csv(clean_path, index=False)
        rel_clean = (
            str(clean_path.relative_to(PROJECT_ROOT))
            if clean_path.is_relative_to(PROJECT_ROOT)
            else str(clean_path)
        )
        audit_trail.append(f"Exported cleaned dataset to '{rel_clean}'.")

        return DataQualityReport(
            audited_at_utc=audited_at,
            passed=True,
            analysis_ready=analysis_ready,
            source_file_path=rel_source,
            original_filename=path.name,
            cleaned_file_path=rel_clean,
            temporal_verification_status="verified",
            detected_time_columns=time_cols,
            verified_granularity=granularity,
            expected_granularity=expected_granularity,
            frequency_consistent=freq_consistent,
            verified_start_date=str(df["timestamp_iso"].iloc[0]),
            verified_end_date=str(df["timestamp_iso"].iloc[-1]),
            requested_coverage_pct=coverage_pct,
            partial_periods_detected=partials,
            initial_row_count=initial_rows,
            verified_row_count=int(len(df)),
            unique_timestamps_count=unique_ts_count,
            invalid_timestamp_count=invalid_count,
            invalid_timestamp_rows=invalid_row_indices[:50],
            exact_duplicate_rows_count=exact_dups,
            duplicate_timestamps_found=dup_ts_count,
            temporal_gaps_detected=gaps,
            is_panel_data=is_panel,
            entity_columns=entity_cols,
            entity_count=entity_count,
            numeric_variables=numeric_vars,
            usable_numeric_variables=usable_numeric_vars,
            constant_variables=constant_vars,
            overall_missing_pct=overall_missing,
            source_metadata=source_metadata or {},
            column_audits=col_audits,
            audit_trail=audit_trail,
            messages=messages,
            warnings=[m.message for m in messages if m.level != "info"],
        )