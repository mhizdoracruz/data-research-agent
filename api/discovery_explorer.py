"""
STAGE B — PHASE B1: INTERACTIVE DATA DISCOVERY, UNIFIED INGESTION & DATASET EXPLORER
(api/discovery_explorer.py)

Provides:
1. Unified DatasetSession contract shared identically by online warehouse datasets
   and local user uploads (CSV, TSV, XLSX, XLS, JSON).
2. Forensic provenance & transformation ledger preservation from raw bytes onward.
3. Deep variable profiling (semantic role, dtype, missingness, unique counts,
   categorical value frequencies, numeric quantiles) for interactive inspection.
4. User-controlled variable & category subset selection + paginated TanStack Table previews.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from api.warehouses import (
    DiscoveryResponse,
    IntegrityVerifier,
    MultiWarehouseConnector,
    TransformationRecord,
    VerifiedDatasetArtifact,
    WarehouseDatasetOption,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SESSIONS_DIR = PROJECT_ROOT / "data" / "processed" / "sessions"
RAW_UPLOADS_DIR = PROJECT_ROOT / "data" / "raw" / "uploads" / "original_bytes"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
RAW_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# 1. FRONTEND-READY EXPLORATION & SESSION SCHEMAS
# ============================================================

SemanticVariableRole = Literal[
    "temporal",
    "numeric_continuous",
    "numeric_discrete",
    "categorical",
    "boolean",
    "identifier_or_text",
]


class CategoryFrequency(BaseModel):
    value: str
    count: int
    percentage: float


class VariableProfile(BaseModel):
    """Complete structural, statistical, and categorical profile of a single column."""

    name: str
    pandas_dtype: str
    semantic_role: SemanticVariableRole
    total_rows: int
    non_null_count: int
    missing_count: int
    missing_pct: float
    unique_count: int
    sample_values: list[Any] = Field(default_factory=list)

    # Populated for categorical / boolean / low-cardinality columns
    top_categories: list[CategoryFrequency] = Field(default_factory=list)

    # Populated for numeric columns
    mean: float | None = None
    std: float | None = None
    min_val: float | None = None
    q25: float | None = None
    median: float | None = None
    q75: float | None = None
    max_val: float | None = None
    zero_count: int | None = None
    negative_count: int | None = None
    iqr_outlier_count: int | None = None

    # Populated for temporal columns
    earliest_timestamp: str | None = None
    latest_timestamp: str | None = None

    # User-controlled state
    selected: bool = True
    exploration_notes: list[str] = Field(default_factory=list)


class DatasetPreviewPage(BaseModel):
    """Paginated slice formatted for TanStack Table consumption."""

    session_id: str
    total_rows: int
    total_columns: int
    offset: int
    limit: int
    columns: list[str]
    rows: list[dict[str, Any]]


class UserSelectionSpec(BaseModel):
    """User-controlled subsetting choices applied before data preparation."""

    selected_columns: list[str] = Field(default_factory=list)
    category_filters: dict[str, list[str]] = Field(default_factory=dict)
    min_year: int | None = None
    max_year: int | None = None

class DatasetVersionRecord(BaseModel):
    """B2-001/B2-002/B2-006/B2-041: Immutable snapshot record for each dataset version."""

    version_id: str
    parent_version_id: str | None = None
    created_at_utc: str
    table_path: str
    sha256_checksum: str
    row_count: int
    column_count: int
    operation_summary: str
    is_baseline: bool = False

class DatasetSession(BaseModel):
    """Stateful session unifying online warehouse artifacts and local uploads."""

    session_id: str
    created_at_utc: str
    updated_at_utc: str
    source_mode: Literal["warehouse_single", "warehouse_merged", "local_upload"]
    dataset_title: str
    provenance_artifacts: list[VerifiedDatasetArtifact] = Field(default_factory=list)

    # Immutable working & versioned table paths
    base_table_path: str
    working_table_path: str
    current_version_id: str | None = None
    baseline_version_id: str | None = None
    version_history: list[DatasetVersionRecord] = Field(default_factory=list)

    row_count: int
    column_count: int
    variable_profiles: list[VariableProfile] = Field(default_factory=list)
    active_selection: UserSelectionSpec = Field(default_factory=UserSelectionSpec)
    transformations: list[TransformationRecord] = Field(default_factory=list)

# ============================================================
# 2. VARIABLE PROFILER ENGINE
# ============================================================

class VariableProfiler:
    """Inspects DataFrame columns to classify semantic roles, categorical levels, and distributions."""

    _TEMPORAL_NAME_HINTS = {"year", "date", "time", "timestamp", "period", "month", "quarter", "day"}

    @classmethod
    def _infer_temporal(cls, series: pd.Series, col_name: str) -> tuple[bool, str | None, str | None]:
        low_name = col_name.lower().strip()
        if pd.api.types.is_datetime64_any_dtype(series):
            valid = series.dropna().sort_values()
            if valid.empty:
                return True, None, None
            return True, str(valid.iloc[0]), str(valid.iloc[-1])

        if low_name in cls._TEMPORAL_NAME_HINTS or any(h in low_name for h in ("date", "year", "timestamp")):
            if pd.api.types.is_integer_dtype(series):
                valid = series.dropna()
                if not valid.empty and valid.between(1800, 2200).mean() >= 0.8:
                    return True, str(int(valid.min())), str(int(valid.max()))
            elif pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
                parsed = pd.to_datetime(series.dropna(), errors="coerce", format="mixed")
                if parsed.notna().mean() >= 0.8 and parsed.notna().sum() >= 2:
                    valid = parsed.dropna().sort_values()
                    return True, valid.iloc[0].strftime("%Y-%m-%d"), valid.iloc[-1].strftime("%Y-%m-%d")

        return False, None, None

    @classmethod
    def profile_dataframe(cls, df: pd.DataFrame, selected_cols: set[str] | None = None) -> list[VariableProfile]:
        profiles: list[VariableProfile] = []
        n_rows = len(df)

        for col in df.columns:
            s = df[col]
            non_null = int(s.notna().sum())
            missing = int(s.isna().sum())
            missing_pct = round((missing / n_rows) * 100, 2) if n_rows > 0 else 0.0
            unique_cnt = int(s.nunique(dropna=True))
            samples = [
                (v.item() if hasattr(v, "item") else str(v) if isinstance(v, (pd.Timestamp, datetime)) else v)
                for v in s.dropna().head(5).tolist()
            ]
            notes: list[str] = []

            if missing_pct > 20.0:
                notes.append(f"High missingness ({missing_pct:.1f}%): consider imputation or exclusion.")
            if unique_cnt <= 1 and non_null > 0:
                notes.append("Zero variance: column contains a single constant value.")

            is_temp, earliest_ts, latest_ts = cls._infer_temporal(s, str(col))
            role: SemanticVariableRole
            top_cats: list[CategoryFrequency] = []
            mean_v = std_v = min_v = q25_v = med_v = q75_v = max_v = None
            zero_cnt = neg_cnt = outlier_cnt = None

            if is_temp:
                role = "temporal"
                if earliest_ts and latest_ts:
                    notes.append(f"Temporal coverage spans {earliest_ts} to {latest_ts}.")
            elif pd.api.types.is_bool_dtype(s) or (unique_cnt == 2 and set(s.dropna().unique()).issubset({0, 1, True, False, "Yes", "No", "yes", "no"})):
                role = "boolean"
                vc = s.dropna().astype(str).value_counts().head(10)
                top_cats = [
                    CategoryFrequency(
                        value=str(k),
                        count=int(cnt),
                        percentage=round((int(cnt) / max(1, non_null)) * 100, 2),
                    )
                    for k, cnt in vc.items()
                ]
            elif pd.api.types.is_numeric_dtype(s):
                role = "numeric_discrete" if (pd.api.types.is_integer_dtype(s) and unique_cnt <= 25) else "numeric_continuous"
                clean_num = pd.to_numeric(s, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
                if not clean_num.empty:
                    mean_v = round(float(clean_num.mean()), 4)
                    std_v = round(float(clean_num.std(ddof=1)), 4) if len(clean_num) > 1 else 0.0
                    min_v = round(float(clean_num.min()), 4)
                    q25_v = round(float(clean_num.quantile(0.25)), 4)
                    med_v = round(float(clean_num.median()), 4)
                    q75_v = round(float(clean_num.quantile(0.75)), 4)
                    max_v = round(float(clean_num.max()), 4)
                    zero_cnt = int((clean_num == 0).sum())
                    neg_cnt = int((clean_num < 0).sum())
                    iqr = q75_v - q25_v
                    if iqr > 0:
                        lower_fence = q25_v - 1.5 * iqr
                        upper_fence = q75_v + 1.5 * iqr
                        outlier_cnt = int(((clean_num < lower_fence) | (clean_num > upper_fence)).sum())
                        if outlier_cnt > 0:
                            notes.append(f"{outlier_cnt} potential IQR outlier(s) outside [{lower_fence:.2f}, {upper_fence:.2f}].")
                    else:
                        outlier_cnt = 0
            else:
                # Object / string column: distinguish categorical vs. high-cardinality identifier/text
                if non_null > 0 and (unique_cnt <= 50 or (unique_cnt / non_null) <= 0.35):
                    role = "categorical"
                    vc = s.dropna().astype(str).value_counts().head(25)
                    top_cats = [
                        CategoryFrequency(
                            value=str(k),
                            count=int(cnt),
                            percentage=round((int(cnt) / max(1, non_null)) * 100, 2),
                        )
                        for k, cnt in vc.items()
                    ]
                else:
                    role = "identifier_or_text"
                    notes.append("High-cardinality text/identifier column.")

            is_selected = True if selected_cols is None else (str(col) in selected_cols)
            profiles.append(
                VariableProfile(
                    name=str(col),
                    pandas_dtype=str(s.dtype),
                    semantic_role=role,
                    total_rows=n_rows,
                    non_null_count=non_null,
                    missing_count=missing,
                    missing_pct=missing_pct,
                    unique_count=unique_cnt,
                    sample_values=samples,
                    top_categories=top_cats,
                    mean=mean_v,
                    std=std_v,
                    min_val=min_v,
                    q25=q25_v,
                    median=med_v,
                    q75=q75_v,
                    max_val=max_v,
                    zero_count=zero_cnt,
                    negative_count=neg_cnt,
                    iqr_outlier_count=outlier_cnt,
                    earliest_timestamp=earliest_ts,
                    latest_timestamp=latest_ts,
                    selected=is_selected,
                    exploration_notes=notes,
                )
            )

        return profiles


# ============================================================
# 3. INTERACTIVE DISCOVERY & EXPLORER SERVICE
# ============================================================

class InteractiveDatasetExplorer:
    """
    Unified service for:
    - Research-topic multi-warehouse discovery (grouped by source & ranked)
    - Loading selected online warehouse dataset(s) OR local CSV/TSV/Excel/JSON files
      into a persistent DatasetSession with SHA-256 provenance
    - Inspecting variable profiles, categorical levels, and paginated preview rows
    - Applying user-controlled variable & category subset selections
    """

    def __init__(self, connector: MultiWarehouseConnector | None = None):
        self.connector = connector or MultiWarehouseConnector()

    @staticmethod
    def _now_utc() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _session_meta_path(session_id: str) -> Path:
        safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "", session_id)
        return SESSIONS_DIR / f"{safe_id}_session.json"

    def save_session(self, session: DatasetSession) -> DatasetSession:
        session.updated_at_utc = self._now_utc()
        meta_path = self._session_meta_path(session.session_id)
        IntegrityVerifier.write_bytes_atomically(
            meta_path, session.model_dump_json(indent=2).encode("utf-8")
        )
        return session

    @staticmethod
    def validate_session_storage_path(rel_or_abs_path: str | Path) -> Path:
        """B2-036: Ensure dataset version files remain strictly inside approved project storage."""
        p = Path(rel_or_abs_path)
        resolved = (PROJECT_ROOT / p).resolve() if not p.is_absolute() else p.resolve()
        approved_roots = (SESSIONS_DIR.resolve(), (PROJECT_ROOT / "data" / "processed").resolve())
        if not any(str(resolved).startswith(str(root)) for root in approved_roots):
            raise PermissionError(f"Path traversal blocked: '{resolved}' is outside approved storage directories.")
        return resolved

    def load_session(self, session_id: str) -> DatasetSession:
        meta_path = self._session_meta_path(session_id)
        if not meta_path.is_file():
            raise FileNotFoundError(f"Dataset session '{session_id}' not found.")
        session = DatasetSession.model_validate_json(meta_path.read_text(encoding="utf-8"))

        # B2-035 & B2-036: Verify active working table path & version integrity on recovery
        working_abs = self.validate_session_storage_path(session.working_table_path)
        if not working_abs.is_file():
            raise FileNotFoundError(
                f"Session '{session_id}' recovery failed: missing working dataset '{session.working_table_path}'."
            )
        if session.current_version_id and session.version_history:
            cur_ver = next((v for v in session.version_history if v.version_id == session.current_version_id), None)
            if cur_ver is None:
                raise ValueError(f"Session '{session_id}' metadata corrupted: current_version_id not in version_history.")
            ver_abs = self.validate_session_storage_path(cur_ver.table_path)
            if not ver_abs.is_file() or not IntegrityVerifier.verify_file_checksum(ver_abs, cur_ver.sha256_checksum):
                raise ValueError(
                    f"Session '{session_id}' integrity check failed for version '{cur_ver.version_id}'."
                )
        return session

    def discover_sources(
        self,
        research_topic: str,
        country_iso3: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> DiscoveryResponse:
        """Step 1 & 2: Discover datasets across warehouses, grouped by source with metadata & rankings."""
        return self.connector.discover(
            topic=research_topic,
            country_iso3=country_iso3,
            latitude=latitude,
            longitude=longitude,
        )

    def create_session_from_warehouse(
        self,
        selected_options: list[WarehouseDatasetOption],
        custom_title: str | None = None,
    ) -> DatasetSession:
        """Step 3 & 4: Verify provenance of selected warehouse dataset(s) and initialize exploration session."""
        if not selected_options:
            raise ValueError("Select at least one WarehouseDatasetOption to initialize a session.")

        now = self._now_utc()
        session_id = f"sess_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"

        if len(selected_options) == 1:
            art = self.connector.fetch_and_verify(selected_options[0])
            if art.retrieval_status != "retrieved_ok" or art.data_validation_status != "validated_tabular_structure":
                raise ValueError(f"Dataset verification failed: {art.failure_reason}")
            artifacts = [art]
            base_csv_rel = art.processed_table_path
            title = custom_title or selected_options[0].title
            mode: Literal["warehouse_single", "warehouse_merged", "local_upload"] = "warehouse_single"
            transforms = list(art.transformations)
        else:
            artifacts, merged_abs = self.connector.fetch_and_merge_indicators(selected_options)
            base_csv_rel = str(merged_abs.relative_to(PROJECT_ROOT))
            title = custom_title or " + ".join(o.title for o in selected_options[:3])
            mode = "warehouse_merged"
            transforms = [
                TransformationRecord(
                    step="merge_verified_warehouse_indicators",
                    details=f"Outer-joined {len(selected_options)} verified warehouse series on shared temporal keys.",
                    timestamp_utc=now,
                )
            ]

        df = pd.read_csv(PROJECT_ROOT / base_csv_rel)
        working_path = SESSIONS_DIR / f"{session_id}_working.csv"
        df.to_csv(working_path, index=False)

        profiles = VariableProfiler.profile_dataframe(df)
        session = DatasetSession(
            session_id=session_id,
            created_at_utc=now,
            updated_at_utc=now,
            source_mode=mode,
            dataset_title=title,
            provenance_artifacts=artifacts,
            base_table_path=base_csv_rel,
            working_table_path=str(working_path.relative_to(PROJECT_ROOT)),
            row_count=int(len(df)),
            column_count=int(len(df.columns)),
            variable_profiles=profiles,
            active_selection=UserSelectionSpec(selected_columns=[str(c) for c in df.columns]),
            transformations=transforms,
        )
        return self.save_session(session)

    def create_session_from_local_file(
        self,
        file_path: str | Path,
        dataset_title: str | None = None,
        sheet_name: str | int = 0,
    ) -> DatasetSession:
        """Step 3 & 4: Preserve raw local upload bytes with SHA-256 hash and initialize exploration session."""
        src = Path(file_path)
        if not src.is_absolute():
            src = PROJECT_ROOT / src
        if not src.is_file():
            raise FileNotFoundError(f"Local dataset file does not exist: {src}")

        ext = src.suffix.lower()
        if ext not in {".csv", ".tsv", ".xlsx", ".xls", ".json"}:
            raise ValueError(f"Unsupported local upload format '{ext}'. Supported: .csv, .tsv, .xlsx, .xls, .json")

        now = self._now_utc()
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        nonce = uuid.uuid4().hex[:8]
        session_id = f"sess_{ts_tag}_{nonce}"

        # Preserve immutable original bytes + SHA-256 checksum
        raw_bytes = src.read_bytes()
        sha256_hex = IntegrityVerifier.compute_sha256_bytes(raw_bytes)
        safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", src.name)
        preserved_raw_path = RAW_UPLOADS_DIR / f"{ts_tag}_{nonce}_{safe_name}"
        IntegrityVerifier.write_bytes_atomically(preserved_raw_path, raw_bytes)
        checksum_ok = IntegrityVerifier.verify_file_checksum(preserved_raw_path, sha256_hex)

        transforms: list[TransformationRecord] = []
        raw_dup_detected = False

        if ext in {".csv", ".tsv"}:
            sep = "\t" if ext == ".tsv" else ","
            fmt_label = "tsv" if ext == ".tsv" else "csv"
            first_line = preserved_raw_path.read_text(encoding="utf-8", errors="replace").splitlines()[0]
            raw_headers = [h.strip().strip('"').strip("'") for h in first_line.split(sep)]
            seen_cols: dict[str, int] = {}
            normalized_headers: list[str] = []
            for h in raw_headers:
                if h in seen_cols:
                    seen_cols[h] += 1
                    raw_dup_detected = True
                    normalized_headers.append(f"{h}_{seen_cols[h]}")
                else:
                    seen_cols[h] = 1
                    normalized_headers.append(h)

            if raw_dup_detected:
                df = pd.read_csv(preserved_raw_path, sep=sep, header=0, names=normalized_headers)
            else:
                df = pd.read_csv(preserved_raw_path, sep=sep)
            transforms.append(
                TransformationRecord(
                    step=f"ingest_local_{fmt_label}",
                    details=f"Parsed local {fmt_label.upper()} '{src.name}'.",
                    timestamp_utc=now,
                )
            )
        elif ext in {".xlsx", ".xls"}:
            df = pd.read_excel(preserved_raw_path, sheet_name=sheet_name)
            fmt_label = "excel"
            transforms.append(
                TransformationRecord(
                    step="ingest_local_excel",
                    details=f"Parsed sheet '{sheet_name}' from '{src.name}'.",
                    timestamp_utc=now,
                )
            )
        else:
            df = pd.read_json(preserved_raw_path)
            fmt_label = "json"
            transforms.append(
                TransformationRecord(
                    step="ingest_local_json",
                    details=f"Parsed local JSON '{src.name}'.",
                    timestamp_utc=now,
                )
            )

        if df.empty or len(df.columns) < 2:
            raise ValueError("Uploaded dataset must contain at least 1 row and 2 columns.")

        # Also normalize pandas .1/.2 suffixes on Excel sheets if duplicate headers existed
        if not raw_dup_detected:
            seen_cols = {}
            new_cols: list[str] = []
            for c in df.columns:
                base_c = re.sub(r"\.\d+$", "", str(c))
                if base_c != str(c) and base_c in seen_cols:
                    seen_cols[base_c] += 1
                    raw_dup_detected = True
                    new_cols.append(f"{base_c}_{seen_cols[base_c]}")
                elif str(c) in seen_cols:
                    seen_cols[str(c)] += 1
                    raw_dup_detected = True
                    new_cols.append(f"{c}_{seen_cols[str(c)]}")
                else:
                    seen_cols[str(c)] = 1
                    new_cols.append(str(c))
            if raw_dup_detected:
                df.columns = new_cols

        if raw_dup_detected:
            transforms.append(
                TransformationRecord(
                    step="deduplicate_column_headers",
                    details="Normalized duplicate column headers with '_2', '_3' suffixes.",
                    timestamp_utc=now,
                )
            )
        base_path = SESSIONS_DIR / f"{session_id}_base.csv"
        working_path = SESSIONS_DIR / f"{session_id}_working.csv"
        df.to_csv(base_path, index=False)
        df.to_csv(working_path, index=False)

        local_artifact = VerifiedDatasetArtifact(
            dataset_id=preserved_raw_path.stem,
            provider_key="local_upload",
            warehouse_name="User Local Upload",
            publisher="User-Supplied Dataset",
            source_classification="open_dataset_repository",
            license_info="User-Supplied Local File",
            license_verification="unverified_check_source",
            source_url=f"file://{src.name}",
            original_filename=src.name,
            original_format=fmt_label,
            raw_bytes_path=str(preserved_raw_path.relative_to(PROJECT_ROOT)),
            processed_table_path=str(base_path.relative_to(PROJECT_ROOT)),
            retrieved_at_utc=now,
            file_size_bytes=len(raw_bytes),
            sha256_checksum=sha256_hex,
            checksum_verified=checksum_ok,
            retrieval_status="retrieved_ok",
            checksum_status="sha256_verified_match" if checksum_ok else "sha256_mismatch",
            source_identity_status="unverified_third_party_host",
            data_validation_status="validated_tabular_structure",
            row_count=int(len(df)),
            column_count=int(len(df.columns)),
            columns=[str(c) for c in df.columns],
            column_dtypes={str(c): str(dt) for c, dt in df.dtypes.items()},
            missing_cell_count=int(df.isna().sum().sum()),
            transformations=transforms,
        )

        profiles = VariableProfiler.profile_dataframe(df)
        session = DatasetSession(
            session_id=session_id,
            created_at_utc=now,
            updated_at_utc=now,
            source_mode="local_upload",
            dataset_title=dataset_title or src.stem,
            provenance_artifacts=[local_artifact],
            base_table_path=str(base_path.relative_to(PROJECT_ROOT)),
            working_table_path=str(working_path.relative_to(PROJECT_ROOT)),
            row_count=int(len(df)),
            column_count=int(len(df.columns)),
            variable_profiles=profiles,
            active_selection=UserSelectionSpec(selected_columns=[str(c) for c in df.columns]),
            transformations=transforms,
        )
        return self.save_session(session)

    def get_preview_page(
        self,
        session_id: str,
        offset: int = 0,
        limit: int = 50,
    ) -> DatasetPreviewPage:
        """Return paginated JSON-safe rows from the session's working table for TanStack Table."""
        session = self.load_session(session_id)
        df = pd.read_csv(PROJECT_ROOT / session.working_table_path)
        safe_offset = max(0, offset)
        safe_limit = max(1, min(500, limit))
        slice_df = df.iloc[safe_offset : safe_offset + safe_limit].copy()

        # Convert NaN/NaT to None for clean JSON serialization
        records = json.loads(slice_df.to_json(orient="records", date_format="iso"))
        return DatasetPreviewPage(
            session_id=session.session_id,
            total_rows=int(len(df)),
            total_columns=int(len(df.columns)),
            offset=safe_offset,
            limit=safe_limit,
            columns=[str(c) for c in df.columns],
            rows=records,
        )

    def apply_user_selection(
        self,
        session_id: str,
        selection: UserSelectionSpec,
    ) -> DatasetSession:
        """
        Step 4: Apply user-controlled variable selection, category filtering, and year bounds
        starting cleanly from base_table_path so selections are reversible and auditable.
        """
        session = self.load_session(session_id)
        df = pd.read_csv(PROJECT_ROOT / session.base_table_path)
        now = self._now_utc()
        applied_notes: list[str] = []

        # 1. Category value filters (applied before column projection so filter columns can be dropped afterward)
        for cat_col, allowed_values in selection.category_filters.items():
            if cat_col in df.columns and allowed_values:
                allowed_set = {str(v) for v in allowed_values}
                before_n = len(df)
                df = df[df[cat_col].astype(str).isin(allowed_set)].copy()
                applied_notes.append(
                    f"Filtered '{cat_col}' to {sorted(allowed_set)} ({before_n} -> {len(df)} rows)."
                )

        # 2. Optional year range filter if 'Year' or date column exists
        if selection.min_year is not None or selection.max_year is not None:
            if "Year" in df.columns:
                yr_series = pd.to_numeric(df["Year"], errors="coerce")
                before_n = len(df)
                if selection.min_year is not None:
                    df = df[yr_series >= selection.min_year]
                    yr_series = pd.to_numeric(df["Year"], errors="coerce")
                if selection.max_year is not None:
                    df = df[yr_series <= selection.max_year]
                applied_notes.append(
                    f"Filtered Year range [{selection.min_year or '*'}..{selection.max_year or '*'}] ({before_n} -> {len(df)} rows)."
                )

        # 3. Column selection
        if selection.selected_columns:
            valid_cols = [c for c in selection.selected_columns if c in df.columns]
            if not valid_cols:
                raise ValueError("None of the requested selected_columns exist in the dataset.")
            if len(valid_cols) < 2:
                raise ValueError("Select at least 2 columns (e.g., a time/category key and a variable) for analysis.")
            df = df[valid_cols].copy()
            applied_notes.append(f"Selected {len(valid_cols)} column(s): {valid_cols}.")

        if df.empty:
            raise ValueError("User filter selection resulted in 0 rows; broaden your category or year filters.")

        working_abs = PROJECT_ROOT / session.working_table_path
        df.to_csv(working_abs, index=False)

        session.row_count = int(len(df))
        session.column_count = int(len(df.columns))
        session.active_selection = selection
        session.variable_profiles = VariableProfiler.profile_dataframe(
            df, selected_cols=set(df.columns)
        )
        session.transformations.append(
            TransformationRecord(
                step="user_variable_and_category_selection",
                details=" | ".join(applied_notes) if applied_notes else "Retained full dataset schema.",
                timestamp_utc=now,
            )
        )
        return self.save_session(session)