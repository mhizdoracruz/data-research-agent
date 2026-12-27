"""
STAGE B — PHASE B2: HARDENED USER-CONTROLLED DATA PREPARATION & VERSIONING ENGINE
(api/data_preparation.py)

Implements B2-001 through B2-050:
- Immutable dataset versioning (v0001_baseline, v0002, ...) with SHA-256 verification (B2-001, B2-002, B2-006, B2-008)
- Append-only structured transformation ledger & audit trail (B2-003, B2-041)
- Atomic persistence, file-lock concurrency guard, & zero-mutation failure recovery (B2-004, B2-005, B2-037, B2-038)
- Rollback to any historical version without deleting ledger history (B2-007)
- Upfront plan/column/type/parameter validation before mutating data (B2-009 to B2-020)
- Exact cell-level diff engine separating imputed, converted, invalidated, and modified cells (B2-021 to B2-027)
- Diagnostic-grounded AI recommendations with evidence, assumptions, limitations, & confidence (B2-028 to B2-034)
- Structured error taxonomy (PreparationError with Validation/Execution/Persistence/Integrity categories) (B2-040)
"""

from __future__ import annotations

import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from api.discovery_explorer import (
    SESSIONS_DIR,
    DatasetSession,
    DatasetVersionRecord,
    InteractiveDatasetExplorer,
    VariableProfiler,
)
from api.warehouses import IntegrityVerifier, TransformationRecord

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ============================================================
# 1. STRUCTURED ERROR TAXONOMY (B2-040)
# ============================================================

PreparationErrorCategory = Literal[
    "ValidationError",
    "ExecutionError",
    "PersistenceError",
    "IntegrityError",
    "ConcurrencyError",
]


class PreparationError(Exception):
    """B2-040: Categorized exception ensuring deterministic failure handling & rollback safety."""

    def __init__(self, category: PreparationErrorCategory, message: str, details: dict[str, Any] | None = None):
        super().__init__(f"[{category}] {message}")
        self.category = category
        self.message = message
        self.details = details or {}


# ============================================================
# 2. CLEANING RULE, RECOMMENDATION & CELL-DIFF SCHEMAS
# ============================================================

MissingStrategy = Literal[
    "drop_rows",
    "impute_mean",
    "impute_median",
    "impute_mode",
    "impute_constant",
    "forward_fill",
    "backward_fill",
    "linear_interpolate",
]

OutlierStrategy = Literal[
    "winsorize_iqr",
    "remove_iqr_rows",
    "clip_bounds",
]

FormatStrategy = Literal[
    "strip_whitespace",
    "lowercase",
    "uppercase",
    "titlecase",
    "to_numeric",
    "to_datetime_iso",
    "replace_values",
]


class MissingValueRule(BaseModel):
    column: str
    strategy: MissingStrategy
    constant_value: Any | None = None
    sort_by_column: str | None = None
    approve_row_order_interpolation: bool = False


class OutlierRule(BaseModel):
    column: str
    strategy: OutlierStrategy
    iqr_multiplier: float = 1.5
    min_bound: float | None = None
    max_bound: float | None = None


class FormatStandardizationRule(BaseModel):
    column: str
    strategy: FormatStrategy
    replace_map: dict[str, Any] = Field(default_factory=dict)


class DeduplicationRule(BaseModel):
    enabled: bool = True
    subset_columns: list[str] | None = None
    keep: Literal["first", "last"] = "first"


class CleaningPlanSpec(BaseModel):
    """
    B2-020: Documented deterministic execution order:
      Step 1: Row Deduplication (deduplication)
      Step 2: Format & Type Standardization (format_rules)
      Step 3: Missing-Value Handling (missing_rules)
      Step 4: Outlier Treatment (outlier_rules)
    """

    deduplication: DeduplicationRule | None = None
    format_rules: list[FormatStandardizationRule] = Field(default_factory=list)
    missing_rules: list[MissingValueRule] = Field(default_factory=list)
    outlier_rules: list[OutlierRule] = Field(default_factory=list)
    reset_to_baseline: bool = False


class ColumnDiffSummary(BaseModel):
    """B2-022 & B2-024: Granular per-column cell modification metrics."""

    column: str
    nulls_before: int
    nulls_after: int
    dtype_before: str
    dtype_after: str
    imputed_cells: int = 0
    converted_cells: int = 0
    invalidated_cells: int = 0
    modified_cells: int = 0
    unique_changed_cells: int = 0
    action_summary: str


class BeforeAfterDiff(BaseModel):
    """B2-021 to B2-027: Exact cell, row, column, and schema comparison."""

    input_version_id: str
    output_version_id: str
    input_sha256: str
    output_sha256: str
    execution_order: list[str]
    rows_before: int
    rows_after: int
    rows_removed: int
    retained_rows: int
    columns_before: int
    columns_after: int
    schema_preserved: bool
    schema_notes: list[str] = Field(default_factory=list)
    total_nulls_before: int
    total_nulls_after: int
    duplicate_rows_removed: int
    total_unique_changed_cells: int
    total_imputed_cells: int
    total_converted_cells: int
    total_invalidated_cells: int
    total_modified_cells: int
    column_diffs: list[ColumnDiffSummary] = Field(default_factory=list)
    applied_steps: list[str] = Field(default_factory=list)


class RecommendationItem(BaseModel):
    """B2-031 & B2-034: Explainable diagnostic recommendation with confidence & limitations."""

    rule_category: Literal["deduplication", "format", "missing_values", "outliers"]
    target_column: str | None = None
    recommended_strategy: str
    confidence: Literal["high", "medium", "heuristic"]
    evidence: str
    rationale: str
    assumptions: str
    limitations: str


class CleaningRecommendation(BaseModel):
    """B2-028 to B2-034: Advisory-only recommendations tied to exact input_version_id."""

    session_id: str
    evaluated_version_id: str
    requires_explicit_user_approval: bool = True
    duplicate_row_count: int
    items: list[RecommendationItem] = Field(default_factory=list)
    suggested_plan: CleaningPlanSpec
    rationale: list[str] = Field(default_factory=list)


class PreparationResult(BaseModel):
    session: DatasetSession
    version_record: DatasetVersionRecord
    diff: BeforeAfterDiff


# ============================================================
# 3. HARDENED DATA PREPARATION & VERSIONING ENGINE
# ============================================================

class InteractiveDataPreparer:
    """Executes validated, versioned, atomic data preparation with rollback & ledger tracking."""

    EXECUTION_ORDER = [
        "1. Deduplication (DeduplicationRule)",
        "2. Format & Type Standardization (FormatStandardizationRule)",
        "3. Missing-Value Handling (MissingValueRule)",
        "4. Outlier Treatment (OutlierRule)",
    ]

    def __init__(self, explorer: InteractiveDatasetExplorer | None = None):
        self.explorer = explorer or InteractiveDatasetExplorer()

    @staticmethod
    def _now_utc() -> str:
        return datetime.now(timezone.utc).isoformat()

    @contextmanager
    def _session_lock(self, session_id: str, timeout_sec: float = 5.0):
        """B2-037: Exclusive lock file preventing concurrent preparation race conditions."""
        lock_path = SESSIONS_DIR / f".{session_id}.prep.lock"
        deadline = time.perf_counter() + timeout_sec
        acquired_fd: int | None = None

        while time.perf_counter() < deadline:
            try:
                acquired_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                os.write(acquired_fd, f"{os.getpid()}:{self._now_utc()}".encode("utf-8"))
                break
            except FileExistsError:
                # Reclaim stale lock older than 30s
                try:
                    if lock_path.exists() and (time.time() - lock_path.stat().st_mtime) > 30.0:
                        lock_path.unlink(missing_ok=True)
                except OSError:
                    pass
                time.sleep(0.05)

        if acquired_fd is None:
            raise PreparationError(
                "ConcurrencyError",
                f"Session '{session_id}' is currently locked by another preparation operation.",
            )
        try:
            yield
        finally:
            try:
                os.close(acquired_fd)
            except OSError:
                pass
            lock_path.unlink(missing_ok=True)

    def _ensure_baseline_version(self, session: DatasetSession) -> tuple[DatasetSession, DatasetVersionRecord]:
        """B2-001/B2-002/B2-008: Initialize immutable v0001_baseline if not yet recorded."""
        if session.version_history and session.current_version_id and session.baseline_version_id:
            cur = next((v for v in session.version_history if v.version_id == session.current_version_id), None)
            if cur is not None:
                return session, cur

        now = self._now_utc()
        working_abs = self.explorer.validate_session_storage_path(session.working_table_path)
        raw_bytes = working_abs.read_bytes()
        sha_hex = IntegrityVerifier.compute_sha256_bytes(raw_bytes)
        df = pd.read_csv(working_abs)

        base_ver_id = f"{session.session_id}_v0001_baseline"
        base_ver_path = SESSIONS_DIR / f"{base_ver_id}.csv"
        IntegrityVerifier.write_bytes_atomically(base_ver_path, raw_bytes)
        if not IntegrityVerifier.verify_file_checksum(base_ver_path, sha_hex):
            raise PreparationError("IntegrityError", "Baseline version checksum verification failed after write.")

        rec = DatasetVersionRecord(
            version_id=base_ver_id,
            parent_version_id=None,
            created_at_utc=now,
            table_path=str(base_ver_path.relative_to(PROJECT_ROOT)),
            sha256_checksum=sha_hex,
            row_count=int(len(df)),
            column_count=int(len(df.columns)),
            operation_summary="Immutable post-selection baseline version.",
            is_baseline=True,
        )
        session.baseline_version_id = base_ver_id
        session.current_version_id = base_ver_id
        session.version_history = [rec]
        session = self.explorer.save_session(session)
        return session, rec

    def _persist_new_version(
        self,
        session: DatasetSession,
        parent_version: DatasetVersionRecord,
        df: pd.DataFrame,
        operation_summary: str,
        ledger_details: str,
        is_baseline: bool = False,
    ) -> tuple[DatasetSession, DatasetVersionRecord]:
        """B2-001/B2-004/B2-006/B2-038: Atomically write & hash-verify new CSV before updating session JSON."""
        now = self._now_utc()
        next_idx = len(session.version_history) + 1
        ver_id = f"{session.session_id}_v{next_idx:04d}"
        ver_path = SESSIONS_DIR / f"{ver_id}.csv"

        csv_bytes = df.to_csv(index=False).encode("utf-8")
        expected_sha = IntegrityVerifier.compute_sha256_bytes(csv_bytes)

        try:
            IntegrityVerifier.write_bytes_atomically(ver_path, csv_bytes)
            if not IntegrityVerifier.verify_file_checksum(ver_path, expected_sha):
                ver_path.unlink(missing_ok=True)
                raise PreparationError("IntegrityError", f"SHA-256 verification failed for '{ver_id}'.")

            # Also update active working_table_path atomically so Phase B1/B3 stay synchronized
            working_abs = self.explorer.validate_session_storage_path(session.working_table_path)
            IntegrityVerifier.write_bytes_atomically(working_abs, csv_bytes)
            if not IntegrityVerifier.verify_file_checksum(working_abs, expected_sha):
                raise PreparationError("IntegrityError", "Working table SHA-256 verification failed.")
        except PreparationError:
            raise
        except Exception as exc:
            ver_path.unlink(missing_ok=True)
            raise PreparationError("PersistenceError", f"Failed to persist version '{ver_id}': {exc}") from exc

        ver_record = DatasetVersionRecord(
            version_id=ver_id,
            parent_version_id=parent_version.version_id,
            created_at_utc=now,
            table_path=str(ver_path.relative_to(PROJECT_ROOT)),
            sha256_checksum=expected_sha,
            row_count=int(len(df)),
            column_count=int(len(df.columns)),
            operation_summary=operation_summary,
            is_baseline=is_baseline,
        )

        session.current_version_id = ver_id
        session.version_history.append(ver_record)
        session.row_count = int(len(df))
        session.column_count = int(len(df.columns))
        session.variable_profiles = VariableProfiler.profile_dataframe(df, selected_cols=set(df.columns))
        session.transformations.append(
            TransformationRecord(
                step="user_approved_data_preparation",
                details=f"[{parent_version.version_id} -> {ver_id}] {ledger_details}",
                timestamp_utc=now,
            )
        )

        try:
            saved_session = self.explorer.save_session(session)
        except Exception as exc:
            ver_path.unlink(missing_ok=True)
            raise PreparationError("PersistenceError", f"Failed to save session metadata: {exc}") from exc

        return saved_session, ver_record

    def rollback_to_version(self, session_id: str, target_version_id: str) -> DatasetSession:
        """B2-007 & B2-047: Restore an earlier version's exact contents & hash without deleting history."""
        with self._session_lock(session_id):
            session = self.explorer.load_session(session_id)
            target = next((v for v in session.version_history if v.version_id == target_version_id), None)
            if target is None:
                raise PreparationError(
                    "ValidationError",
                    f"Target version '{target_version_id}' does not exist in session '{session_id}'.",
                )

            target_abs = self.explorer.validate_session_storage_path(target.table_path)
            if not target_abs.is_file():
                raise PreparationError(
                    "PersistenceError",
                    f"Version file missing on disk: '{target.table_path}'.",
                )
            if not IntegrityVerifier.verify_file_checksum(target_abs, target.sha256_checksum):
                raise PreparationError(
                    "IntegrityError",
                    f"SHA-256 mismatch detected on version '{target_version_id}'; rollback aborted.",
                )

            raw_bytes = target_abs.read_bytes()
            working_abs = self.explorer.validate_session_storage_path(session.working_table_path)
            IntegrityVerifier.write_bytes_atomically(working_abs, raw_bytes)
            if not IntegrityVerifier.verify_file_checksum(working_abs, target.sha256_checksum):
                raise PreparationError("IntegrityError", "Working table checksum mismatch after rollback.")

            df = pd.read_csv(working_abs)
            prev_id = session.current_version_id
            session.current_version_id = target.version_id
            session.row_count = target.row_count
            session.column_count = target.column_count
            session.variable_profiles = VariableProfiler.profile_dataframe(df, selected_cols=set(df.columns))
            session.transformations.append(
                TransformationRecord(
                    step="rollback_dataset_version",
                    details=f"Rolled back active version from '{prev_id}' to '{target.version_id}' (SHA-256: {target.sha256_checksum[:12]}...).",
                    timestamp_utc=self._now_utc(),
                )
            )
            return self.explorer.save_session(session)

    # ------------------------------------------------------------
    # AI-ASSISTED DIAGNOSTIC RECOMMENDATIONS (B2-028 to B2-034)
    # ------------------------------------------------------------

    def recommend_cleaning_plan(self, session_id: str) -> CleaningRecommendation:
        """B2-028–B2-034: Fresh, evidence-backed advisory recommendations requiring user approval."""
        session = self.explorer.load_session(session_id)
        session, cur_ver = self._ensure_baseline_version(session)
        ver_abs = self.explorer.validate_session_storage_path(cur_ver.table_path)
        df = pd.read_csv(ver_abs)

        dup_count = int(df.duplicated().sum())
        temporal_cols = [p.name for p in session.variable_profiles if p.semantic_role == "temporal" and p.name in df.columns]

        # B2-029: Verify temporal column suitability (non-null, strictly sortable without duplicate timestamps)
        suitable_temporal_col: str | None = None
        for tcol in temporal_cols:
            s_t = df[tcol]
            if s_t.isna().sum() == 0 and s_t.nunique() == len(df):
                suitable_temporal_col = tcol
                break

        dedup = DeduplicationRule(enabled=dup_count > 0, keep="first") if dup_count > 0 else None
        fmt_rules: list[FormatStandardizationRule] = []
        miss_rules: list[MissingValueRule] = []
        out_rules: list[OutlierRule] = []
        items: list[RecommendationItem] = []

        if dup_count > 0:
            items.append(
                RecommendationItem(
                    rule_category="deduplication",
                    target_column=None,
                    recommended_strategy="drop_duplicates(keep='first')",
                    confidence="high",
                    evidence=f"Detected {dup_count} exact duplicate row(s) across all {len(df.columns)} columns.",
                    rationale="Exact duplicate records bias sample size, standard errors, and frequency counts.",
                    assumptions="Identical rows represent repeated ingestion rather than distinct observations.",
                    limitations="Does not merge near-duplicates differing by minor typos.",
                )
            )

        for prof in session.variable_profiles:
            col = prof.name
            if col not in df.columns:
                continue

            if prof.semantic_role in ("categorical", "identifier_or_text") and pd.api.types.is_object_dtype(df[col]):
                s_non_null = df[col].dropna().astype(str)
                ws_count = int((s_non_null != s_non_null.str.strip()).sum())
                if ws_count > 0:
                    fmt_rules.append(FormatStandardizationRule(column=col, strategy="strip_whitespace"))
                    items.append(
                        RecommendationItem(
                            rule_category="format",
                            target_column=col,
                            recommended_strategy="strip_whitespace",
                            confidence="high",
                            evidence=f"{ws_count} cell(s) in '{col}' contain leading or trailing spaces.",
                            rationale="Whitespace causes identical categories (e.g., 'Health' vs 'Health ') to split.",
                            assumptions="Leading/trailing whitespace carries no semantic meaning.",
                            limitations="Does not unify capitalization differences unless lowercase/titlecase is also selected.",
                        )
                    )

            if prof.missing_count > 0 and prof.non_null_count > 0:
                if prof.semantic_role in ("numeric_continuous", "numeric_discrete"):
                    if suitable_temporal_col is not None and prof.missing_pct <= 15.0:
                        miss_rules.append(
                            MissingValueRule(
                                column=col,
                                strategy="linear_interpolate",
                                sort_by_column=suitable_temporal_col,
                            )
                        )
                        items.append(
                            RecommendationItem(
                                rule_category="missing_values",
                                target_column=col,
                                recommended_strategy="linear_interpolate",
                                confidence="medium",
                                evidence=(
                                    f"'{col}' has {prof.missing_count} missing value(s) ({prof.missing_pct}%) "
                                    f"with verified unique temporal index '{suitable_temporal_col}'."
                                ),
                                rationale="Linear interpolation preserves smooth temporal trajectories across isolated gaps.",
                                assumptions=f"Observations change approximately linearly between adjacent '{suitable_temporal_col}' periods.",
                                limitations="Underestimates volatility during abrupt regime shocks; unsuitable for long multi-period gaps.",
                            )
                        )
                    elif (prof.iqr_outlier_count or 0) > 0:
                        miss_rules.append(MissingValueRule(column=col, strategy="impute_median"))
                        items.append(
                            RecommendationItem(
                                rule_category="missing_values",
                                target_column=col,
                                recommended_strategy="impute_median",
                                confidence="high",
                                evidence=(
                                    f"'{col}' has {prof.missing_count} missing value(s) ({prof.missing_pct}%) "
                                    f"and {prof.iqr_outlier_count} extreme IQR value(s)."
                                ),
                                rationale="The sample median resists distortion from extreme tail values.",
                                assumptions="Values are missing at random (MAR) and central tendency is representative.",
                                limitations="Reduces sample variance and attenuates covariance with other variables.",
                            )
                        )
                    else:
                        miss_rules.append(MissingValueRule(column=col, strategy="impute_mean"))
                        items.append(
                            RecommendationItem(
                                rule_category="missing_values",
                                target_column=col,
                                recommended_strategy="impute_mean",
                                confidence="heuristic",
                                evidence=f"'{col}' has {prof.missing_count} missing value(s) ({prof.missing_pct}%) and 0 IQR outliers.",
                                rationale="Mean imputation preserves the sample average when no extreme tail values are present.",
                                assumptions="Data are Missing Completely at Random (MCAR) without strong skewness.",
                                limitations="Artificially narrows standard deviation and confidence intervals.",
                            )
                        )
                elif prof.semantic_role in ("categorical", "boolean"):
                    miss_rules.append(MissingValueRule(column=col, strategy="impute_mode"))
                    items.append(
                        RecommendationItem(
                            rule_category="missing_values",
                            target_column=col,
                            recommended_strategy="impute_mode",
                            confidence="heuristic",
                            evidence=f"Categorical column '{col}' has {prof.missing_count} missing value(s) ({prof.missing_pct}%).",
                            rationale="Mode imputation assigns the most frequent observed category.",
                            assumptions="Missing labels follow the dominant category distribution.",
                            limitations="Inflates the modal category share; consider impute_constant('Unknown') if missingness is informative.",
                        )
                    )

            # B2-030: Distinguish IQR fence exceedances from formal skewness
            if prof.semantic_role == "numeric_continuous" and (prof.iqr_outlier_count or 0) > 0:
                num_s = pd.to_numeric(df[col], errors="coerce").dropna()
                skew_val = float(num_s.skew()) if len(num_s) >= 3 else 0.0
                out_rules.append(OutlierRule(column=col, strategy="winsorize_iqr", iqr_multiplier=1.5))
                items.append(
                    RecommendationItem(
                        rule_category="outliers",
                        target_column=col,
                        recommended_strategy="winsorize_iqr(1.5)",
                        confidence="medium",
                        evidence=(
                            f"Detected {prof.iqr_outlier_count} observation(s) outside 1.5x IQR fences "
                            f"(sample skewness = {skew_val:.2f})."
                        ),
                        rationale="Winsorization caps extreme values at IQR fences without discarding the entire row.",
                        assumptions="Extreme fence exceedances reflect measurement noise or transient spikes rather than structural regimes.",
                        limitations=(
                            "IQR fences flag tail distance, not skewness alone; if the distribution is genuinely heavy-tailed "
                            "or skewed, winsorizing alters upper/lower tail moments."
                        ),
                    )
                )

        rationale_list = [f"[{it.confidence.upper()}] {it.evidence} -> {it.rationale}" for it in items]
        if not rationale_list:
            rationale_list.append("No duplicate rows, missing values, or 1.5x IQR outliers detected in current version.")

        plan = CleaningPlanSpec(
            deduplication=dedup,
            format_rules=fmt_rules,
            missing_rules=miss_rules,
            outlier_rules=out_rules,
        )
        return CleaningRecommendation(
            session_id=session.session_id,
            evaluated_version_id=cur_ver.version_id,
            requires_explicit_user_approval=True,
            duplicate_row_count=dup_count,
            items=items,
            suggested_plan=plan,
            rationale=rationale_list,
        )

    # ------------------------------------------------------------
    # UPFRONT PLAN VALIDATION (B2-009 to B2-019)
    # ------------------------------------------------------------

    @staticmethod
    def _validate_plan_upfront(df: pd.DataFrame, plan: CleaningPlanSpec) -> None:
        """B2-009–B2-019: Validate all rules, columns, types, and bounds BEFORE executing any mutation."""
        if plan.deduplication and plan.deduplication.enabled and plan.deduplication.subset_columns:
            missing_keys = [c for c in plan.deduplication.subset_columns if c not in df.columns]
            if missing_keys:
                raise PreparationError(
                    "ValidationError",
                    f"Deduplication subset column(s) do not exist: {missing_keys}.",
                )

        # Track which columns are scheduled for to_numeric / to_datetime_iso in step 2
        scheduled_numeric_cols = {
            r.column for r in plan.format_rules if r.strategy == "to_numeric"
        }

        for frule in plan.format_rules:
            if frule.column not in df.columns:
                raise PreparationError("ValidationError", f"Format rule references unknown column '{frule.column}'.")
            if frule.strategy == "replace_values" and not frule.replace_map:
                raise PreparationError(
                    "ValidationError",
                    f"replace_values rule on '{frule.column}' requires a non-empty replace_map.",
                )

        for mrule in plan.missing_rules:
            col = mrule.column
            if col not in df.columns:
                raise PreparationError("ValidationError", f"Missing-value rule references unknown column '{col}'.")

            s = df[col]
            is_num_after_fmt = pd.api.types.is_numeric_dtype(s) or (col in scheduled_numeric_cols)

            if mrule.strategy in ("impute_mean", "impute_median", "linear_interpolate"):
                if not is_num_after_fmt:
                    # Check if coercible to numeric
                    coerced = pd.to_numeric(s, errors="coerce")
                    if coerced.notna().sum() == 0:
                        raise PreparationError(
                            "ValidationError",
                            f"Strategy '{mrule.strategy}' requires a numeric column, but '{col}' is non-numeric ('{s.dtype}').",
                        )
                if s.dropna().empty and col not in scheduled_numeric_cols:
                    raise PreparationError(
                        "ValidationError",
                        f"Cannot compute '{mrule.strategy}' on entirely missing column '{col}'.",
                    )

            if mrule.strategy == "impute_mode" and s.dropna().empty:
                raise PreparationError(
                    "ValidationError",
                    f"Cannot compute 'impute_mode' on entirely missing column '{col}'.",
                )

            if mrule.strategy == "impute_constant" and mrule.constant_value is None:
                raise PreparationError(
                    "ValidationError",
                    f"Strategy 'impute_constant' on '{col}' requires a non-null constant_value.",
                )

            # B2-014: Interpolation requires valid sort_by_column OR explicit approve_row_order_interpolation=True
            if mrule.strategy == "linear_interpolate":
                if mrule.sort_by_column is not None:
                    if mrule.sort_by_column not in df.columns:
                        raise PreparationError(
                            "ValidationError",
                            f"Interpolation sort_by_column '{mrule.sort_by_column}' does not exist.",
                        )
                    if df[mrule.sort_by_column].isna().any():
                        raise PreparationError(
                            "ValidationError",
                            f"Interpolation sort_by_column '{mrule.sort_by_column}' contains missing values.",
                        )
                elif not mrule.approve_row_order_interpolation:
                    raise PreparationError(
                        "ValidationError",
                        f"linear_interpolate on '{col}' requires either a valid 'sort_by_column' "
                        "or explicit 'approve_row_order_interpolation=True'.",
                    )

        for orule in plan.outlier_rules:
            col = orule.column
            if col not in df.columns:
                raise PreparationError("ValidationError", f"Outlier rule references unknown column '{col}'.")
            if orule.iqr_multiplier <= 0:
                raise PreparationError(
                    "ValidationError",
                    f"Outlier iqr_multiplier must be positive (got {orule.iqr_multiplier}).",
                )
            if orule.strategy == "clip_bounds":
                if orule.min_bound is None and orule.max_bound is None:
                    raise PreparationError(
                        "ValidationError",
                        f"clip_bounds on '{col}' requires at least one of min_bound or max_bound.",
                    )
                if (
                    orule.min_bound is not None
                    and orule.max_bound is not None
                    and orule.min_bound > orule.max_bound
                ):
                    raise PreparationError(
                        "ValidationError",
                        f"clip_bounds min_bound ({orule.min_bound}) cannot exceed max_bound ({orule.max_bound}).",
                    )
            if not pd.api.types.is_numeric_dtype(df[col]) and col not in scheduled_numeric_cols:
                coerced = pd.to_numeric(df[col], errors="coerce")
                if coerced.notna().sum() == 0:
                    raise PreparationError(
                        "ValidationError",
                        f"Outlier rule '{orule.strategy}' requires a numeric column, but '{col}' is '{df[col].dtype}'.",
                    )

    # ------------------------------------------------------------
    # EXECUTION & CELL-LEVEL DIFF ENGINE (B2-001 to B2-027)
    # ------------------------------------------------------------

    def apply_cleaning_plan(
        self,
        session_id: str,
        plan: CleaningPlanSpec,
    ) -> PreparationResult:
        """Execute user-approved cleaning plan atomically, creating a new immutable dataset version."""
        with self._session_lock(session_id):
            session = self.explorer.load_session(session_id)
            session, cur_ver = self._ensure_baseline_version(session)

            # B2-008: Reset to baseline creates a new version from baseline_version_id without deleting history
            if plan.reset_to_baseline:
                base_ver = next((v for v in session.version_history if v.version_id == session.baseline_version_id), None)
                if base_ver is None:
                    raise PreparationError("PersistenceError", "Baseline version record missing from session history.")
                source_ver = base_ver
            else:
                source_ver = cur_ver

            source_abs = self.explorer.validate_session_storage_path(source_ver.table_path)
            if not source_abs.is_file() or not IntegrityVerifier.verify_file_checksum(source_abs, source_ver.sha256_checksum):
                raise PreparationError(
                    "IntegrityError",
                    f"Input version '{source_ver.version_id}' failed SHA-256 verification prior to execution.",
                )

            df_before = pd.read_csv(source_abs)
            # B2-009: Validate all rules upfront before modifying anything
            self._validate_plan_upfront(df_before, plan)

            # Assign stable internal row index to compute exact cell-level diffs on surviving rows
            df = df_before.copy()
            df["__orig_row_idx__"] = np.arange(len(df), dtype=np.int64)

            orig_cols = [str(c) for c in df_before.columns]
            rows_before = int(len(df_before))
            cols_before = int(len(df_before.columns))
            nulls_before_total = int(df_before.isna().sum().sum())
            nulls_before_col = {c: int(df_before[c].isna().sum()) for c in orig_cols}
            dtypes_before_col = {c: str(df_before[c].dtype) for c in orig_cols}

            col_actions: dict[str, list[str]] = {c: [] for c in orig_cols}
            col_imputed: dict[str, int] = {c: 0 for c in orig_cols}
            col_converted: dict[str, int] = {c: 0 for c in orig_cols}
            col_invalidated: dict[str, int] = {c: 0 for c in orig_cols}
            col_modified: dict[str, int] = {c: 0 for c in orig_cols}

            applied_steps: list[str] = []
            dup_removed = 0

            if plan.reset_to_baseline:
                applied_steps.append(f"Initialized from immutable baseline '{source_ver.version_id}'.")

            
            # Step 1: Deduplication (B2-010)
            if plan.deduplication and plan.deduplication.enabled:
                subset = plan.deduplication.subset_columns or orig_cols
                before_n = len(df)
                df = df.drop_duplicates(subset=subset, keep=plan.deduplication.keep).reset_index(drop=True)
                dup_removed = before_n - len(df)
                applied_steps.append(
                    f"Deduplicated rows (subset={plan.deduplication.subset_columns or 'all'}, keep='{plan.deduplication.keep}'): removed {dup_removed} duplicate(s)."
                )

            # Step 2: Format & Type Standardization (B2-015, B2-016, B2-019)
            for frule in plan.format_rules:
                col = frule.column
                orig_s = df[col].copy()
                was_na = orig_s.isna()

                if frule.strategy == "strip_whitespace":
                    df[col] = df[col].apply(lambda v: v.strip() if isinstance(v, str) else v)
                    changed = int((~was_na & (orig_s.astype(str) != df[col].astype(str))).sum())
                    col_converted[col] += changed
                    msg = f"Trimmed whitespace ({changed} cell(s) converted)"

                elif frule.strategy == "lowercase":
                    df[col] = df[col].apply(lambda v: v.lower() if isinstance(v, str) else v)
                    changed = int((~was_na & (orig_s.astype(str) != df[col].astype(str))).sum())
                    col_converted[col] += changed
                    msg = f"Converted text to lowercase ({changed} cell(s) converted)"

                elif frule.strategy == "uppercase":
                    df[col] = df[col].apply(lambda v: v.upper() if isinstance(v, str) else v)
                    changed = int((~was_na & (orig_s.astype(str) != df[col].astype(str))).sum())
                    col_converted[col] += changed
                    msg = f"Converted text to uppercase ({changed} cell(s) converted)"

                elif frule.strategy == "titlecase":
                    df[col] = df[col].apply(lambda v: v.title() if isinstance(v, str) else v)
                    changed = int((~was_na & (orig_s.astype(str) != df[col].astype(str))).sum())
                    col_converted[col] += changed
                    msg = f"Converted text to titlecase ({changed} cell(s) converted)"

                elif frule.strategy == "to_numeric":
                    cleaned_str = (
                        df[col]
                        .astype(str)
                        .str.replace(r"[%,$€£₦,\s]", "", regex=True)
                        .replace({"nan": np.nan, "None": np.nan, "<NA>": np.nan, "": np.nan})
                    )
                    numeric_s = pd.to_numeric(cleaned_str, errors="coerce")
                    newly_invalid = int((~was_na & numeric_s.isna()).sum())
                    valid_converted = int((~was_na & numeric_s.notna()).sum())
                    df[col] = numeric_s
                    col_converted[col] += valid_converted
                    col_invalidated[col] += newly_invalid
                    msg = (
                        f"Converted to numeric ({valid_converted} cell(s) parsed; "
                        f"{newly_invalid} unparseable value(s) invalidated to NaN)"
                    )

                elif frule.strategy == "to_datetime_iso":
                    parsed_dt = pd.to_datetime(df[col], errors="coerce", format="mixed")
                    newly_invalid = int((~was_na & parsed_dt.isna()).sum())
                    valid_converted = int((~was_na & parsed_dt.notna()).sum())
                    df[col] = parsed_dt.dt.strftime("%Y-%m-%d")
                    col_converted[col] += valid_converted
                    col_invalidated[col] += newly_invalid
                    msg = (
                        f"Standardized dates to ISO YYYY-MM-DD ({valid_converted} cell(s) parsed; "
                        f"{newly_invalid} invalid date(s) set to NaN)"
                    )

                elif frule.strategy == "replace_values":
                    matched_mask = ~was_na & df[col].isin(list(frule.replace_map.keys()))
                    matched_cnt = int(matched_mask.sum())
                    unmatched_keys = [k for k in frule.replace_map.keys() if not (~was_na & (df[col] == k)).any()]
                    df[col] = df[col].replace(frule.replace_map)
                    col_modified[col] += matched_cnt
                    msg = (
                        f"Replaced values ({matched_cnt} cell(s) matched; "
                        f"unmatched map keys={unmatched_keys})"
                    )
                else:
                    raise PreparationError("ValidationError", f"Unsupported format strategy '{frule.strategy}'.")

                col_actions[col].append(msg)
                applied_steps.append(f"[{col}] {msg}.")

            # Step 3: Missing-Value Handling (B2-011 to B2-014)
            for mrule in plan.missing_rules:
                col = mrule.column
                na_mask = df[col].isna()
                na_count = int(na_mask.sum())
                if na_count == 0:
                    col_actions[col].append(f"Skipped '{mrule.strategy}' (0 missing values)")
                    continue

                if mrule.strategy == "drop_rows":
                    df = df[~na_mask].reset_index(drop=True)
                    msg = f"Dropped {na_count} row(s) with missing '{col}'"

                elif mrule.strategy == "impute_mean":
                    num_s = pd.to_numeric(df[col], errors="coerce")
                    if num_s.dropna().empty:
                        raise PreparationError("ExecutionError", f"Cannot compute mean on empty numeric column '{col}'.")
                    fill_val = float(num_s.mean())
                    df[col] = num_s.fillna(fill_val)
                    col_imputed[col] += na_count
                    msg = f"Imputed {na_count} cell(s) with mean={fill_val:.4f}"

                elif mrule.strategy == "impute_median":
                    num_s = pd.to_numeric(df[col], errors="coerce")
                    if num_s.dropna().empty:
                        raise PreparationError("ExecutionError", f"Cannot compute median on empty numeric column '{col}'.")
                    fill_val = float(num_s.median())
                    df[col] = num_s.fillna(fill_val)
                    col_imputed[col] += na_count
                    msg = f"Imputed {na_count} cell(s) with median={fill_val:.4f}"

                elif mrule.strategy == "impute_mode":
                    modes = df[col].dropna().mode()
                    if modes.empty:
                        raise PreparationError("ExecutionError", f"Cannot compute mode on empty column '{col}'.")
                    fill_val = modes.iloc[0]
                    df[col] = df[col].fillna(fill_val)
                    col_imputed[col] += na_count
                    msg = f"Imputed {na_count} cell(s) with mode='{fill_val}'"

                elif mrule.strategy == "impute_constant":
                    df[col] = df[col].fillna(mrule.constant_value)
                    col_imputed[col] += na_count
                    msg = f"Imputed {na_count} cell(s) with constant='{mrule.constant_value}'"

                elif mrule.strategy == "forward_fill":
                    df[col] = df[col].ffill()
                    resolved = na_count - int(df[col].isna().sum())
                    col_imputed[col] += resolved
                    msg = f"Forward-filled {resolved}/{na_count} missing cell(s)"

                elif mrule.strategy == "backward_fill":
                    df[col] = df[col].bfill()
                    resolved = na_count - int(df[col].isna().sum())
                    col_imputed[col] += resolved
                    msg = f"Backward-filled {resolved}/{na_count} missing cell(s)"

                elif mrule.strategy == "linear_interpolate":
                    if mrule.sort_by_column:
                        df = df.sort_values(mrule.sort_by_column, kind="mergesort").reset_index(drop=True)
                    num_s = pd.to_numeric(df[col], errors="coerce")
                    df[col] = num_s.interpolate(method="linear", limit_direction="both")
                    resolved = na_count - int(df[col].isna().sum())
                    col_imputed[col] += resolved
                    order_note = f"sorted by '{mrule.sort_by_column}'" if mrule.sort_by_column else "approved row order"
                    msg = f"Linearly interpolated {resolved}/{na_count} missing cell(s) ({order_note})"
                else:
                    raise PreparationError("ValidationError", f"Unsupported missing strategy '{mrule.strategy}'.")

                col_actions[col].append(msg)
                applied_steps.append(f"[{col}] {msg}.")

            # Step 4: Outlier Treatment (B2-017, B2-018)
            for orule in plan.outlier_rules:
                col = orule.column
                num_s = pd.to_numeric(df[col], errors="coerce")
                valid_num = num_s.dropna()
                if valid_num.empty:
                    raise PreparationError("ExecutionError", f"Outlier treatment failed: '{col}' has 0 finite numeric values.")

                if orule.strategy in ("winsorize_iqr", "remove_iqr_rows"):
                    q1 = float(valid_num.quantile(0.25))
                    q3 = float(valid_num.quantile(0.75))
                    iqr = q3 - q1
                    low_b = q1 - orule.iqr_multiplier * iqr
                    high_b = q3 + orule.iqr_multiplier * iqr
                else:
                    low_b = orule.min_bound if orule.min_bound is not None else float(valid_num.min())
                    high_b = orule.max_bound if orule.max_bound is not None else float(valid_num.max())

                outlier_mask = (num_s < low_b) | (num_s > high_b)
                out_count = int(outlier_mask.sum())

                if orule.strategy == "remove_iqr_rows":
                    df = df[~outlier_mask].reset_index(drop=True)
                    msg = f"Removed {out_count} outlier row(s) outside bounds [{low_b:.4f}, {high_b:.4f}]"
                else:
                    df[col] = num_s.clip(lower=low_b, upper=high_b)
                    col_modified[col] += out_count
                    msg = f"Capped {out_count} outlier value(s) to bounds [{low_b:.4f}, {high_b:.4f}]"

                col_actions[col].append(msg)
                applied_steps.append(f"[{col}] {msg}.")

            # B2-026: Reject transformations yielding 0 surviving rows
            if df.empty:
                raise PreparationError(
                    "ExecutionError",
                    "Transformation rejected: 0 rows remain after applying cleaning rules.",
                )

            # B2-021 & B2-025: Exact cell-level comparison & schema preservation check
            surviving_orig_indices = df["__orig_row_idx__"].to_numpy()
            df_final = df.drop(columns=["__orig_row_idx__"]).reset_index(drop=True)

            final_cols = [str(c) for c in df_final.columns]
            schema_preserved = final_cols == orig_cols
            schema_notes: list[str] = []
            if not schema_preserved:
                schema_notes.append(f"Schema changed from {orig_cols} to {final_cols}.")

            df_before_aligned = df_before.iloc[surviving_orig_indices].reset_index(drop=True)
            col_diffs: list[ColumnDiffSummary] = []
            total_unique_changed = 0

            for col in final_cols:
                s_orig = df_before_aligned[col]
                s_new = df_final[col]
                orig_na = s_orig.isna()
                new_na = s_new.isna()

                # Cell is unchanged if both are NaN or their normalized values match
                both_na = orig_na & new_na
                if pd.api.types.is_numeric_dtype(s_orig) and pd.api.types.is_numeric_dtype(s_new):
                    vals_equal = np.isclose(
                        pd.to_numeric(s_orig, errors="coerce").fillna(0.0),
                        pd.to_numeric(s_new, errors="coerce").fillna(0.0),
                        rtol=1e-9,
                        atol=1e-12,
                    ) & (~orig_na & ~new_na)
                else:
                    vals_equal = (s_orig.astype(str) == s_new.astype(str)) & (~orig_na & ~new_na)

                unique_changed = int((~(both_na | vals_equal)).sum())
                total_unique_changed += unique_changed

                col_diffs.append(
                    ColumnDiffSummary(
                        column=col,
                        nulls_before=nulls_before_col.get(col, 0),
                        nulls_after=int(df_final[col].isna().sum()),
                        dtype_before=dtypes_before_col.get(col, "unknown"),
                        dtype_after=str(df_final[col].dtype),
                        imputed_cells=col_imputed.get(col, 0),
                        converted_cells=col_converted.get(col, 0),
                        invalidated_cells=col_invalidated.get(col, 0),
                        modified_cells=col_modified.get(col, 0),
                        unique_changed_cells=unique_changed,
                        action_summary="; ".join(col_actions.get(col, [])) or "Unchanged",
                    )
                )

            op_summary = "; ".join(applied_steps) if applied_steps else "No-op preparation snapshot."
            saved_session, new_ver = self._persist_new_version(
                session=session,
                parent_version=source_ver,
                df=df_final,
                operation_summary=op_summary,
                ledger_details=op_summary,
                is_baseline=False,
            )

            diff = BeforeAfterDiff(
                input_version_id=source_ver.version_id,
                output_version_id=new_ver.version_id,
                input_sha256=source_ver.sha256_checksum,
                output_sha256=new_ver.sha256_checksum,
                execution_order=self.EXECUTION_ORDER,
                rows_before=rows_before,
                rows_after=int(len(df_final)),
                rows_removed=rows_before - int(len(df_final)),
                retained_rows=int(len(df_final)),
                columns_before=cols_before,
                columns_after=int(len(df_final.columns)),
                schema_preserved=schema_preserved,
                schema_notes=schema_notes,
                total_nulls_before=nulls_before_total,
                total_nulls_after=int(df_final.isna().sum().sum()),
                duplicate_rows_removed=dup_removed,
                total_unique_changed_cells=total_unique_changed,
                total_imputed_cells=sum(col_imputed.values()),
                total_converted_cells=sum(col_converted.values()),
                total_invalidated_cells=sum(col_invalidated.values()),
                total_modified_cells=sum(col_modified.values()),
                column_diffs=col_diffs,
                applied_steps=applied_steps,
            )
            return PreparationResult(session=saved_session, version_record=new_ver, diff=diff)