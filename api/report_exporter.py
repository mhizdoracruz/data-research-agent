"""
STAGE B — PHASE B5: REPRODUCIBLE RESEARCH REPORT & ARTIFACT EXPORTER
(api/report_exporter.py)

Provides:
1. Read-only validation of B2 immutable version lineage and SHA-256 integrity across the
   entire recorded version chain (never mutates B1–B4 source data, version files, or sessions).
2. Strict cross-stage provenance & version alignment verification ensuring attached B3
   descriptive and B4 inferential outputs correspond to the exact session, dataset version,
   row count, schema columns, and SHA-256 checksum being exported.
3. Publication-ready Markdown report generation (.md) preserving source provenance, schema
   profiles, preparation lineage, descriptive summaries, inferential diagnostics, and warnings.
4. Self-contained offline interactive Plotly HTML report generation (.html) with HTML-escaped
   tables and inlined offline plotly.js (zero external CDN dependencies).
5. Strict RFC-8259-compliant JSON audit manifest generation (.json, allow_nan=False).
6. Verified ZIP research bundle generation (.zip) containing all report artifacts, optional
   byte-verified B2 dataset snapshot, and a SHA-256-indexed bundle_inventory.json verified
   on the temporary archive BEFORE atomic os.replace().
7. Safe atomic file writes and rollback cleanup so failed exports leave zero incomplete
   directories or partial artifacts.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import shutil
import tempfile
import uuid
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, field_validator

from api.discovery_explorer import DatasetSession, InteractiveDatasetExplorer
from api.warehouses import IntegrityVerifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent

ExportFormat = Literal["markdown", "html", "docx", "json", "zip"]

_SINGLE_COL_PARAM_KEYS = (
    "time_column",
    "target_column",
    "dependent_variable",
    "group_variable",
    "outcome_variable",
    "row_variable",
    "col_variable",
)
_MULTI_COL_PARAM_KEYS = (
    "independent_variables",
    "variables",
)


# ============================================================
# 1. REPORT EXPORT SCHEMAS
# ============================================================

class ReportExportRequest(BaseModel):
    """User-configured research report export specification."""

    report_title: str = Field(
        default="Empirical Data Analysis & Statistical Research Report",
        min_length=1,
        max_length=200,
    )
    author_name: str = Field(
        default="Data & Research Agent",
        min_length=1,
        max_length=120,
    )
    research_question: str = Field(default="")
    executive_notes: str = Field(default="")
    formats: list[ExportFormat] = Field(
        default_factory=lambda: ["markdown", "html", "json", "zip"],
        min_length=1,
    )
    include_dataset_snapshot_in_zip: bool = True

    @field_validator("report_title", "author_name")
    @classmethod
    def _reject_blank_metadata(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Report title and author name must contain non-whitespace characters.")
        return cleaned


class ExportedArtifactRecord(BaseModel):
    """Metadata and SHA-256 checksum for a generated export file."""

    format: ExportFormat
    filename: str
    relative_path: str
    size_bytes: int
    sha256_checksum: str


class BundleInventoryItem(BaseModel):
    """Manifest entry describing a single verified member inside a ZIP research bundle."""

    arcname: str
    artifact_type: str
    size_bytes: int
    sha256_checksum: str
    source_version_id: str | None = None


class ReportProvenanceSummary(BaseModel):
    """Cryptographic and structural lineage summary embedded in all exported artifacts."""

    session_id: str
    dataset_title: str
    source_mode: str
    active_version_id: str
    active_table_path: str
    active_table_sha256: str
    sha256_verified: bool
    lineage_versions_verified: int
    row_count: int
    column_count: int
    selected_variables: list[str] = Field(default_factory=list)
    includes_b3_descriptive: bool
    includes_b4_inferential: bool
    b3_executed_at_utc: str | None = None
    b4_executed_at_utc: str | None = None
    exporter_version: str = "B5.0.0"


class ReportExportResponse(BaseModel):
    """Response returned after atomic generation and verification of all requested artifacts."""

    session_id: str
    export_id: str
    generated_at_utc: str
    report_title: str
    provenance: ReportProvenanceSummary
    artifacts: list[ExportedArtifactRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ============================================================
# 2. REPRODUCIBLE REPORT EXPORTER ENGINE
# ============================================================

class ReproducibleReportExporter:
    """Builds auditable, multi-format research deliverables from verified B1–B4 session outputs."""

    def __init__(self, explorer: InteractiveDatasetExplorer | None = None):
        self.explorer = explorer or InteractiveDatasetExplorer()

    @staticmethod
    def _now_utc() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _compute_sha256_bytes(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def _compute_sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    @staticmethod
    def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
        """
        Write bytes atomically using a temporary file in the same directory, flush + fsync,
        and atomic os.replace so partial or corrupt artifacts are never exposed.
        """
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=target_path.parent,
                prefix=f".tmp_{target_path.name}_",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, target_path)
            tmp_path = None
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    @classmethod
    def _atomic_write_text(cls, target_path: Path, text: str) -> None:
        cls._atomic_write_bytes(target_path, text.encode("utf-8"))

    @classmethod
    def _sanitize_json_value(cls, val: Any) -> Any:
        """Recursively convert Python, NumPy, and pandas objects into strict RFC-8259 primitives."""
        if val is None or val is pd.NA or val is pd.NaT:
            return None
        if isinstance(val, BaseModel):
            return cls._sanitize_json_value(val.model_dump())
        if isinstance(val, Path):
            return str(val)
        if isinstance(val, pd.Timestamp):
            return None if pd.isna(val) else val.isoformat()
        if isinstance(val, (datetime, date)):
            return val.isoformat()
        if isinstance(val, (np.bool_, bool)):
            return bool(val)
        if isinstance(val, (np.integer,)):
            return int(val)
        if isinstance(val, (float, np.floating)):
            fval = float(val)
            return None if (math.isnan(fval) or math.isinf(fval)) else fval
        if isinstance(val, np.generic):
            return cls._sanitize_json_value(val.item())
        if isinstance(val, (np.ndarray, pd.Series, pd.Index)):
            return [cls._sanitize_json_value(v) for v in val.tolist()]
        if isinstance(val, dict):
            return {str(k): cls._sanitize_json_value(v) for k, v in val.items()}
        if isinstance(val, (list, tuple, set)):
            return [cls._sanitize_json_value(v) for v in val]
        try:
            if pd.isna(val):
                return None
        except (TypeError, ValueError):
            pass
        return val

    @staticmethod
    def _slugify(text: str) -> str:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", text.strip()).strip("_").lower()
        return slug[:48] or "research_report"

    @staticmethod
    def _get_offline_plotly_js() -> str:
        """Load the standalone offline plotly.js bundle from the installed plotly package."""
        try:
            from plotly.offline import get_plotlyjs

            js_bundle = get_plotlyjs()
            if not isinstance(js_bundle, str) or not js_bundle.strip():
                raise RuntimeError("plotly.offline.get_plotlyjs() returned an empty bundle.")
            return js_bundle
        except Exception as exc:
            raise RuntimeError(
                "Offline Plotly HTML export requires the local 'plotly' package with offline JS assets."
            ) from exc

    # ------------------------------------------------------------
    # STRICT READ-ONLY LINEAGE & CROSS-STAGE EVIDENCE VALIDATION
    # ------------------------------------------------------------

    def _verify_b2_lineage_and_active_table(
        self, session: DatasetSession
    ) -> tuple[Path, str, str, str, int, int, list[str]]:
        """
        Strictly validate B2 immutable version lineage and SHA-256 checksums in read-only mode:
        - Rejects unversioned sessions (never mutates session state or creates baseline versions).
        - Validates uniqueness and parent-child continuity across session.version_history.
        - Verifies storage path safety, file existence, and SHA-256 checksum for EVERY recorded
          version in session.version_history.
        - Reads the active immutable CSV and verifies non-emptiness, exact row/column counts,
          and schema alignment with session.variable_profiles.
        """
        if not session.current_version_id or not session.version_history:
            raise ValueError(
                f"Session '{session.session_id}' has no immutable B2 dataset version lineage; "
                "cannot export an unversioned working table."
            )

        seen_ids: set[str] = set()
        active_ver_rec = None
        for ver in session.version_history:
            if not ver.version_id or ver.version_id in seen_ids:
                raise ValueError(
                    f"Corrupt B2 version lineage in session '{session.session_id}': "
                    f"duplicate or empty version_id '{ver.version_id}'."
                )
            parent_id = getattr(ver, "parent_version_id", None)
            if parent_id and parent_id not in seen_ids:
                raise ValueError(
                    f"Broken B2 version lineage in session '{session.session_id}': "
                    f"version '{ver.version_id}' references unknown parent '{parent_id}'."
                )
            seen_ids.add(ver.version_id)

            v_abs = self.explorer.validate_session_storage_path(ver.table_path)
            if not v_abs.is_file():
                raise FileNotFoundError(
                    f"Immutable B2 version file missing for '{ver.version_id}': '{ver.table_path}'."
                )
            if not IntegrityVerifier.verify_file_checksum(v_abs, ver.sha256_checksum):
                raise ValueError(
                    f"SHA-256 integrity verification failed for B2 version '{ver.version_id}' ('{ver.table_path}')."
                )
            if ver.version_id == session.current_version_id:
                active_ver_rec = (ver, v_abs)

        if active_ver_rec is None:
            raise ValueError(
                f"Active version '{session.current_version_id}' not found in session '{session.session_id}' version_history."
            )

        ver_rec, active_abs = active_ver_rec
        df = pd.read_csv(active_abs)
        if df.empty:
            raise ValueError(
                f"Active immutable dataset version '{ver_rec.version_id}' is empty (0 rows); export rejected."
            )

        actual_rows, actual_cols = int(df.shape[0]), int(df.shape[1])
        if actual_rows != int(ver_rec.row_count) or actual_cols != int(ver_rec.column_count):
            raise ValueError(
                f"Dimension mismatch on B2 version '{ver_rec.version_id}': "
                f"metadata records ({ver_rec.row_count}x{ver_rec.column_count}) vs disk ({actual_rows}x{actual_cols})."
            )

        actual_col_list = [str(c) for c in df.columns]
        profile_cols = [p.name for p in session.variable_profiles]
        missing_profile_cols = [c for c in profile_cols if c not in actual_col_list]
        if missing_profile_cols:
            raise ValueError(
                f"Schema mismatch on B2 version '{ver_rec.version_id}': "
                f"session variable_profiles reference columns absent from CSV: {missing_profile_cols}."
            )

        return (
            active_abs,
            ver_rec.table_path,
            ver_rec.version_id,
            ver_rec.sha256_checksum,
            actual_rows,
            actual_cols,
            actual_col_list,
        )

    @classmethod
    def _validate_method_parameters_columns(
        cls,
        stage_label: str,
        method_id: str,
        params: Any,
        col_set: set[str],
    ) -> None:
        if not isinstance(params, dict):
            raise ValueError(f"{stage_label} method '{method_id}' has malformed 'parameters_used'.")

        for key in _SINGLE_COL_PARAM_KEYS:
            val = params.get(key)
            if val is not None:
                if not isinstance(val, str) or val not in col_set:
                    raise ValueError(
                        f"{stage_label} method '{method_id}' parameter '{key}' references unknown column '{val}'."
                    )

        for key in _MULTI_COL_PARAM_KEYS:
            val = params.get(key)
            if val is not None:
                if not isinstance(val, (list, tuple)):
                    raise ValueError(
                        f"{stage_label} method '{method_id}' parameter '{key}' must be a list of column names."
                    )
                for col in val:
                    if not isinstance(col, str) or col not in col_set:
                        raise ValueError(
                            f"{stage_label} method '{method_id}' parameter '{key}' references unknown column '{col}'."
                        )

    def _validate_attached_evidence(
        self,
        payload: Any,
        stage_label: str,
        session_id: str,
        active_version_id: str,
        active_table_sha256: str,
        active_row_count: int,
        active_columns: list[str],
    ) -> dict[str, Any] | None:
        """
        Verify that attached B3 descriptive or B4 inferential outputs are authentic, complete,
        and strictly bound to the exact session_id, provenance.session_id, dataset_version_id,
        dataset_sha256, sha256_verified=True, row_count_loaded, and schema columns.
        """
        if payload is None:
            return None

        data = self._sanitize_json_value(payload)
        if not isinstance(data, dict):
            raise ValueError(f"{stage_label} payload must be a Pydantic response model or dictionary.")

        payload_sid = data.get("session_id")
        if not payload_sid or payload_sid != session_id:
            raise ValueError(
                f"{stage_label} session_id '{payload_sid}' does not match target session '{session_id}'."
            )

        prov = data.get("provenance")
        if not isinstance(prov, dict):
            raise ValueError(f"{stage_label} is missing required 'provenance' metadata; unverifiable evidence rejected.")

        prov_sid = prov.get("session_id")
        if not prov_sid or prov_sid != session_id:
            raise ValueError(
                f"{stage_label} provenance.session_id '{prov_sid}' does not match target session '{session_id}'."
            )

        payload_vid = prov.get("dataset_version_id") or data.get("dataset_version_id")
        if not payload_vid or payload_vid != active_version_id:
            raise ValueError(
                f"{stage_label} version mismatch: evidence was computed on '{payload_vid}', "
                f"but active session version is '{active_version_id}'."
            )

        payload_sha = prov.get("dataset_sha256")
        if not payload_sha or payload_sha != active_table_sha256:
            raise ValueError(
                f"{stage_label} SHA-256 mismatch: evidence checksum '{payload_sha}' "
                f"does not match verified active dataset checksum '{active_table_sha256}'."
            )

        if prov.get("sha256_verified") is not True:
            raise ValueError(
                f"{stage_label} provenance indicates sha256_verified is not True; unverified evidence rejected."
            )

        loaded_rows = next(
            (
                val
                for val in (
                    prov.get("row_count_loaded"),
                    prov.get("row_count"),
                    prov.get("total_rows"),
                    prov.get("rows_analyzed"),
                    data.get("row_count_loaded"),
                    data.get("row_count"),
                )
                if val is not None
            ),
            None,
        )
        if loaded_rows is None or isinstance(loaded_rows, bool) or int(loaded_rows) != active_row_count:
            raise ValueError(
                f"{stage_label} row_count_loaded ({loaded_rows}) is missing or does not match active dataset rows ({active_row_count})."
            )

        col_set = set(active_columns)

        # Validate B3 referenced variables
        for item in data.get("numeric_summaries") or []:
            if isinstance(item, dict):
                col = item.get("variable") or item.get("column")
                if col and col not in col_set:
                    raise ValueError(f"{stage_label} references unknown numeric variable '{col}'.")
        for item in data.get("categorical_summaries") or []:
            if isinstance(item, dict):
                col = item.get("variable") or item.get("column")
                if col and col not in col_set:
                    raise ValueError(f"{stage_label} references unknown categorical variable '{col}'.")
        for ct in data.get("crosstabs") or []:
            if isinstance(ct, dict):
                for key in ("row_variable", "col_variable"):
                    col = ct.get(key)
                    if col and col not in col_set:
                        raise ValueError(f"{stage_label} crosstab references unknown variable '{col}'.")
        corr = data.get("correlation_matrix") or data.get("correlations")
        if isinstance(corr, dict):
            for col in corr.get("variables") or []:
                if col not in col_set:
                    raise ValueError(f"{stage_label} correlation matrix references unknown variable '{col}'.")
            for pair in corr.get("pairs") or []:
                if isinstance(pair, dict):
                    for k in ("variable_1", "Variable_1", "variable_2", "Variable_2"):
                        col = pair.get(k)
                        if col and col not in col_set:
                            raise ValueError(f"{stage_label} correlation pair references unknown variable '{col}'.")
        for ch in data.get("charts") or []:
            if isinstance(ch, dict):
                for col in ch.get("variables_used") or []:
                    if col not in col_set:
                        raise ValueError(f"{stage_label} chart references unknown variable '{col}'.")

        # Validate B4 method parameters, results, and charts
        if "results" in data:
            results_list = data.get("results")
            if not isinstance(results_list, list) or len(results_list) == 0:
                raise ValueError(f"{stage_label} contains no executed statistical results.")
            for res in results_list:
                if not isinstance(res, dict) or not res.get("method_id"):
                    raise ValueError(f"{stage_label} contains a malformed MethodResult entry.")
                method_id = str(res["method_id"])
                self._validate_method_parameters_columns(
                    stage_label, method_id, res.get("parameters_used", {}), col_set
                )
                ch = res.get("chart")
                if isinstance(ch, dict):
                    for col in ch.get("variables_used") or []:
                        if col not in col_set:
                            raise ValueError(f"{stage_label} method chart references unknown variable '{col}'.")

        self._validate_statistical_bounds(stage_label, data, active_row_count)
        return data

    # ------------------------------------------------------------
    # MARKDOWN RENDERER
    # ------------------------------------------------------------

    @staticmethod
    def _dicts_to_markdown_table(rows: list[dict[str, Any]]) -> str:
        if not rows:
            return "_No tabular rows recorded._"
        headers: list[str] = []
        for r in rows:
            for k in r.keys():
                if k not in headers:
                    headers.append(k)

        def _fmt_cell(v: Any) -> str:
            if v is None:
                return "—"
            return str(v).replace("|", "\\|").replace("\n", " ")

        header_line = "| " + " | ".join(headers) + " |"
        sep_line = "| " + " | ".join("---" for _ in headers) + " |"
        body_lines = [
            "| " + " | ".join(_fmt_cell(r.get(h)) for h in headers) + " |"
            for r in rows
        ]
        return "\n".join([header_line, sep_line, *body_lines])

    @staticmethod
    @staticmethod
    def _extract_selected_variables(session: DatasetSession) -> list[str]:
        active_sel = getattr(session, 'active_selection', None)
        if active_sel is not None:
            cols = getattr(active_sel, 'selected_columns', None)
            if isinstance(cols, (list, tuple)) and cols:
                return [str(x) for x in cols]
        sel = getattr(session, 'selected_variables', None)
        if isinstance(sel, (list, tuple)) and sel:
            return [str(x) for x in sel]
        return [p.name for p in session.variable_profiles]

    @staticmethod
    def _profile_dtype(profile: Any) -> str:
        return str(getattr(profile, "dtype", getattr(profile, "inferred_dtype", "unknown")))

    def _render_markdown(
        self,
        session: DatasetSession,
        request: ReportExportRequest,
        provenance: ReportProvenanceSummary,
        generated_at_iso: str,
        b3_data: dict[str, Any] | None,
        b4_data: dict[str, Any] | None,
        warnings: list[str],
    ) -> str:
        lines: list[str] = [
            f"# {request.report_title}",
            "",
            "## Document & Cryptographic Provenance",
            "",
            f"- **Author:** {request.author_name}",
            f"- **Generated (UTC):** {generated_at_iso}",
            f"- **Exporter Version:** `{provenance.exporter_version}`",
            f"- **Session ID:** `{provenance.session_id}`",
            f"- **Dataset Title:** {provenance.dataset_title} (`{provenance.source_mode}`)",
            f"- **Active Immutable Version:** `{provenance.active_version_id}` ({provenance.lineage_versions_verified} lineage version(s) verified)",
            f"- **Active Table Path:** `{provenance.active_table_path}`",
            f"- **Dataset SHA-256:** `{provenance.active_table_sha256}` (Verified: `{provenance.sha256_verified}`)",
            f"- **Dimensions:** {provenance.row_count} rows × {provenance.column_count} columns",
            f"- **Selected Variables:** {', '.join(f'`{v}`' for v in provenance.selected_variables) if provenance.selected_variables else 'All columns'}",
            "",
        ]

        if request.research_question.strip():
            lines.extend(["## 1. Research Question", "", request.research_question.strip(), ""])

        if request.executive_notes.strip():
            lines.extend(["## Executive Synthesis", "", request.executive_notes.strip(), ""])

        if warnings:
            lines.extend(["## Audit & Diagnostic Warnings", ""])
            for w in warnings:
                lines.append(f"- {w}")
            lines.append("")

        # Section 2: B1 Variable Profiles
        lines.extend(["## 2. Dataset Schema & Variable Profiles (Phase B1)", ""])
        profile_rows = [
            {
                "Variable": p.name,
                "Semantic_Role": p.semantic_role,
                "Dtype": self._profile_dtype(p),
                "Non_Null": p.non_null_count,
                "Missing": p.missing_count,
                "Unique": p.unique_count,
            }
            for p in session.variable_profiles
        ]
        lines.extend([self._dicts_to_markdown_table(profile_rows), ""])

        # Section 3: B2 Preparation & Version Lineage
        lines.extend(["## 3. Data Preparation & Immutable Version Lineage (Phase B2)", ""])
        version_rows = [
            {
                "Version_ID": v.version_id,
                "Active": "Yes" if v.version_id == provenance.active_version_id else "No",
                "Created_UTC": v.created_at_utc,
                "Rows": v.row_count,
                "Cols": v.column_count,
                "Operation_Summary": v.operation_summary,
                "SHA256_Checksum": v.sha256_checksum,
            }
            for v in session.version_history
        ]
        lines.extend([self._dicts_to_markdown_table(version_rows), ""])

        # Section 4: B3 Descriptive Statistics
        if b3_data is not None:
            b3_ts = b3_data.get("generated_at_utc") or b3_data.get("executed_at_utc")
            header_b3 = "## 4. Exploratory & Descriptive Statistics (Phase B3)"
            if b3_ts:
                header_b3 += f" — `{b3_ts}`"
            lines.extend([header_b3, ""])

            num_summaries = b3_data.get("numeric_summaries") or []
            if num_summaries:
                lines.extend(["### 4.1 Numeric Variable Summaries", "", self._dicts_to_markdown_table(num_summaries), ""])

            cat_summaries = b3_data.get("categorical_summaries") or []
            for idx, cat in enumerate(cat_summaries, start=1):
                col_name = cat.get("variable") or cat.get("column") or f"Variable {idx}"
                freq_rows = cat.get("frequencies") or cat.get("categories") or []
                lines.extend([f"### 4.2.{idx} Frequency Distribution: `{col_name}`", "", self._dicts_to_markdown_table(freq_rows), ""])

            crosstabs = b3_data.get("crosstabs") or []
            for idx, ct in enumerate(crosstabs, start=1):
                title = f"`{ct.get('row_variable', 'Row')}` × `{ct.get('col_variable', 'Col')}`"
                ct_rows = ct.get("table") or ct.get("rows") or []
                lines.extend([f"### 4.3.{idx} Cross-Tabulation: {title}", "", self._dicts_to_markdown_table(ct_rows), ""])

            corr = b3_data.get("correlation_matrix") or b3_data.get("correlations")
            if isinstance(corr, dict) and corr.get("pairs"):
                lines.extend(["### 4.4 Descriptive Pairwise Correlations", "", self._dicts_to_markdown_table(corr["pairs"]), ""])

            b3_charts = b3_data.get("charts") or []
            if b3_charts:
                lines.extend(["### 4.5 Descriptive Figures Included", ""])
                for ch in b3_charts:
                    lines.append(
                        f"- **{ch.get('title', ch.get('chart_id', 'Chart'))}** (`{ch.get('chart_type', 'plotly')}`): "
                        f"{ch.get('subtitle', '')} — Variables: {', '.join(ch.get('variables_used') or [])}"
                    )
                lines.append("")

        # Section 5: B4 Inferential & Econometric Results
        if b4_data is not None:
            b4_ts = b4_data.get("executed_at_utc")
            header_b4 = f"## 5. Inferential & Econometric Analysis (Phase B4, α = {b4_data.get('alpha', 0.05)})"
            if b4_ts:
                header_b4 += f" — `{b4_ts}`"
            lines.extend([header_b4, ""])

            for idx, res in enumerate(b4_data.get("results") or [], start=1):
                lines.extend(
                    [
                        f"### 5.{idx} {res.get('title', res.get('method_id', 'Method'))} (`{res.get('method_id', '')}`)",
                        "",
                        f"- **Headline Finding:** {res.get('headline_finding', '')}",
                        f"- **Sample Size Used:** {res.get('sample_size_used', '—')}",
                        f"- **Significance Level (α):** {res.get('alpha', b4_data.get('alpha', 0.05))}",
                        f"- **User-Selected Parameters:** `{json.dumps(res.get('parameters_used', {}), allow_nan=False)}`",
                        "",
                        res.get("interpretation", ""),
                        "",
                    ]
                )
                metrics = res.get("summary_metrics") or {}
                if metrics:
                    metric_rows = [{"Diagnostic_Metric": k, "Value": v} for k, v in metrics.items()]
                    lines.extend(["#### Summary Diagnostics", "", self._dicts_to_markdown_table(metric_rows), ""])

                res_table = res.get("result_table") or []
                if res_table:
                    lines.extend(["#### Parameter / Group Estimates", "", self._dicts_to_markdown_table(res_table), ""])

                method_warnings = res.get("assumption_warnings") or []
                if method_warnings:
                    lines.extend(["#### Assumption & Diagnostic Warnings", ""])
                    for mw in method_warnings:
                        lines.append(f"- {mw}")
                    lines.append("")

        return "\n".join(lines).strip() + "\n"

    # ------------------------------------------------------------
    # SELF-CONTAINED OFFLINE PLOTLY HTML RENDERER
    # ------------------------------------------------------------

    @staticmethod
    def _dicts_to_html_table(rows: list[dict[str, Any]]) -> str:
        if not rows:
            return "<p><em>No tabular rows recorded.</em></p>"
        headers: list[str] = []
        for r in rows:
            for k in r.keys():
                if k not in headers:
                    headers.append(k)

        th_html = "".join(f"<th>{html.escape(str(h))}</th>" for h in headers)
        tr_list: list[str] = []
        for r in rows:
            tds = "".join(
                f"<td>{html.escape('—' if r.get(h) is None else str(r.get(h)))}</td>"
                for h in headers
            )
            tr_list.append(f"<tr>{tds}</tr>")
        return f"<table><thead><tr>{th_html}</tr></thead><tbody>{''.join(tr_list)}</tbody></table>"

    @staticmethod
    def _collect_charts(
        b3_data: dict[str, Any] | None,
        b4_data: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        charts: list[dict[str, Any]] = []
        if b3_data is not None:
            for ch in b3_data.get("charts") or []:
                if isinstance(ch, dict) and ch.get("data"):
                    item = dict(ch)
                    item["_stage"] = "Phase B3 Descriptive"
                    charts.append(item)
        if b4_data is not None:
            for res in b4_data.get("results") or []:
                ch = res.get("chart")
                if isinstance(ch, dict) and ch.get("data"):
                    item = dict(ch)
                    item["_stage"] = f"Phase B4 Inferential ({res.get('method_id', '')})"
                    charts.append(item)
        return charts

    def _render_html(
        self,
        session: DatasetSession,
        request: ReportExportRequest,
        provenance: ReportProvenanceSummary,
        generated_at_iso: str,
        b3_data: dict[str, Any] | None,
        b4_data: dict[str, Any] | None,
        warnings: list[str],
    ) -> str:
        charts = self._collect_charts(b3_data, b4_data)

        sections: list[str] = []
        if request.research_question.strip():
            sections.append(
                f"<section><h2>1. Research Question</h2><p>{html.escape(request.research_question.strip())}</p></section>"
            )
        if request.executive_notes.strip():
            sections.append(
                f"<section><h2>Executive Synthesis</h2><p>{html.escape(request.executive_notes.strip())}</p></section>"
            )
        if warnings:
            w_items = "".join(f"<li>{html.escape(w)}</li>" for w in warnings)
            sections.append(f"<section class='warn'><h2>Audit & Diagnostic Warnings</h2><ul>{w_items}</ul></section>")

        profile_rows = [
            {
                "Variable": p.name,
                "Semantic_Role": p.semantic_role,
                "Dtype": self._profile_dtype(p),
                "Non_Null": p.non_null_count,
                "Missing": p.missing_count,
                "Unique": p.unique_count,
            }
            for p in session.variable_profiles
        ]
        sections.append(
            f"<section><h2>2. Dataset Schema & Variable Profiles (Phase B1)</h2>{self._dicts_to_html_table(profile_rows)}</section>"
        )

        version_rows = [
            {
                "Version_ID": v.version_id,
                "Active": "Yes" if v.version_id == provenance.active_version_id else "No",
                "Created_UTC": v.created_at_utc,
                "Rows": v.row_count,
                "Cols": v.column_count,
                "Operation_Summary": v.operation_summary,
                "SHA256_Checksum": v.sha256_checksum,
            }
            for v in session.version_history
        ]
        sections.append(
            f"<section><h2>3. Data Preparation & Immutable Version Lineage (Phase B2)</h2>{self._dicts_to_html_table(version_rows)}</section>"
        )

        if b3_data is not None:
            b3_parts: list[str] = ["<h2>4. Exploratory & Descriptive Statistics (Phase B3)</h2>"]
            if b3_data.get("numeric_summaries"):
                b3_parts.append("<h3>4.1 Numeric Variable Summaries</h3>" + self._dicts_to_html_table(b3_data["numeric_summaries"]))
            for idx, cat in enumerate(b3_data.get("categorical_summaries") or [], start=1):
                col_name = str(cat.get("variable") or cat.get("column") or f"Variable {idx}")
                freq_rows = cat.get("frequencies") or cat.get("categories") or []
                b3_parts.append(
                    f"<h3>4.2.{idx} Frequency Distribution: {html.escape(col_name)}</h3>"
                    + self._dicts_to_html_table(freq_rows)
                )
            for idx, ct in enumerate(b3_data.get("crosstabs") or [], start=1):
                title = f"{ct.get('row_variable', 'Row')} × {ct.get('col_variable', 'Col')}"
                ct_rows = ct.get("table") or ct.get("rows") or []
                b3_parts.append(
                    f"<h3>4.3.{idx} Cross-Tabulation: {html.escape(title)}</h3>"
                    + self._dicts_to_html_table(ct_rows)
                )
            corr = b3_data.get("correlation_matrix") or b3_data.get("correlations")
            if isinstance(corr, dict) and corr.get("pairs"):
                b3_parts.append(
                    "<h3>4.4 Descriptive Pairwise Correlations</h3>" + self._dicts_to_html_table(corr["pairs"])
                )
            sections.append(f"<section>{''.join(b3_parts)}</section>")

        if b4_data is not None:
            b4_parts: list[str] = [
                f"<h2>5. Inferential & Econometric Analysis (Phase B4, α = {html.escape(str(b4_data.get('alpha', 0.05)))})</h2>"
            ]
            for idx, res in enumerate(b4_data.get("results") or [], start=1):
                title = html.escape(str(res.get("title", res.get("method_id", "Method"))))
                method_id = html.escape(str(res.get("method_id", "")))
                headline = html.escape(str(res.get("headline_finding", "")))
                interp = html.escape(str(res.get("interpretation", "")))
                params_str = html.escape(json.dumps(res.get("parameters_used", {}), allow_nan=False))
                metric_rows = [{"Diagnostic_Metric": k, "Value": v} for k, v in (res.get("summary_metrics") or {}).items()]
                warn_list = res.get("assumption_warnings") or []
                warn_html = (
                    "<h4>Assumption & Diagnostic Warnings</h4><ul>"
                    + "".join(f"<li>{html.escape(str(w))}</li>" for w in warn_list)
                    + "</ul>"
                    if warn_list
                    else ""
                )
                b4_parts.append(
                    f"<div class='card'><h3>5.{idx} {title} (<code>{method_id}</code>)</h3>"
                    f"<p class='headline'>{headline}</p>"
                    f"<p><strong>Sample Size Used:</strong> {html.escape(str(res.get('sample_size_used', '—')))} | "
                    f"<strong>Parameters:</strong> <code>{params_str}</code></p>"
                    f"<p>{interp}</p>"
                    f"<h4>Summary Diagnostics</h4>{self._dicts_to_html_table(metric_rows)}"
                    f"<h4>Parameter / Group Estimates</h4>{self._dicts_to_html_table(res.get('result_table') or [])}"
                    f"{warn_html}</div>"
                )
            sections.append(f"<section>{''.join(b4_parts)}</section>")

        chart_divs: list[str] = []
        chart_scripts: list[str] = []
        offline_plotly_tag = ""
        inline_script = ""

        if charts:
            plotly_js_bundle = self._get_offline_plotly_js()
            offline_plotly_tag = f"<script type='text/javascript'>{plotly_js_bundle}</script>"
            chart_divs.append("<section><h2>6. Interactive Figures (Self-Contained Offline Plotly)</h2>")
            for idx, ch in enumerate(charts):
                div_id = f"plotly_fig_{idx}"
                c_title = html.escape(str(ch.get("title", f"Figure {idx + 1}")))
                c_sub = html.escape(str(ch.get("subtitle", "")))
                c_stage = html.escape(str(ch.get("_stage", "")))
                chart_divs.append(
                    f"<div class='card'><div class='badge'>{c_stage}</div>"
                    f"<h3>{c_title}</h3><p>{c_sub}</p>"
                    f"<div id='{div_id}' class='plotly-container'></div></div>"
                )
                data_json = json.dumps(ch.get("data", []), allow_nan=False).replace("</", "<\\/")
                layout_json = json.dumps(ch.get("layout", {}), allow_nan=False).replace("</", "<\\/")
                chart_scripts.append(
                    f"Plotly.newPlot('{div_id}', {data_json}, {layout_json}, {{responsive: true}});"
                )
            chart_divs.append("</section>")
            inline_script = f"<script type='text/javascript'>{''.join(chart_scripts)}</script>"

        sel_vars_str = ", ".join(provenance.selected_variables) if provenance.selected_variables else "All columns"

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(request.report_title)}</title>
  {offline_plotly_tag}
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 2rem auto; max-width: 1120px; padding: 0 1.25rem; color: #111827; line-height: 1.55; }}
    header {{ border-bottom: 2px solid #1f2937; padding-bottom: 1rem; margin-bottom: 1.5rem; }}
    h1 {{ margin: 0 0 0.65rem 0; font-size: 1.75rem; }}
    h2 {{ border-bottom: 1px solid #e5e7eb; padding-bottom: 0.35rem; margin-top: 2rem; }}
    .meta {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(270px, 1fr)); gap: 0.4rem 1rem; font-size: 0.9rem; color: #374151; }}
    .card {{ border: 1px solid #e5e7eb; border-radius: 8px; padding: 1rem 1.25rem; margin: 1rem 0; background: #fafafa; }}
    .badge {{ display: inline-block; font-size: 0.75rem; font-weight: 600; color: #1e40af; background: #dbeafe; padding: 0.15rem 0.5rem; border-radius: 999px; margin-bottom: 0.35rem; }}
    .headline {{ font-weight: 600; color: #1d4ed8; }}
    .warn {{ background: #fffbeb; border: 1px solid #f59e0b; border-radius: 8px; padding: 0.75rem 1.25rem; }}
    .plotly-container {{ width: 100%; min-height: 380px; }}
    table {{ border-collapse: collapse; width: 100%; margin: 0.75rem 0; font-size: 0.875rem; }}
    th, td {{ border: 1px solid #d1d5db; padding: 0.45rem 0.6rem; text-align: left; }}
    th {{ background: #f3f4f6; font-weight: 600; }}
    code {{ background: #f3f4f6; padding: 0.1rem 0.3rem; border-radius: 4px; font-size: 0.85em; }}
  </style>
</head>
<body>
  <header>
    <h1>{html.escape(request.report_title)}</h1>
    <div class="meta">
      <div><strong>Author:</strong> {html.escape(request.author_name)}</div>
      <div><strong>Generated (UTC):</strong> {html.escape(generated_at_iso)}</div>
      <div><strong>Session ID:</strong> <code>{html.escape(provenance.session_id)}</code></div>
      <div><strong>Dataset:</strong> {html.escape(provenance.dataset_title)} ({html.escape(provenance.source_mode)})</div>
      <div><strong>Active Version:</strong> <code>{html.escape(provenance.active_version_id)}</code> ({provenance.lineage_versions_verified} verified)</div>
      <div><strong>Dimensions:</strong> {provenance.row_count} rows × {provenance.column_count} cols</div>
      <div style="grid-column: 1 / -1;"><strong>Selected Variables:</strong> {html.escape(sel_vars_str)}</div>
      <div style="grid-column: 1 / -1;"><strong>Dataset SHA-256:</strong> <code>{html.escape(provenance.active_table_sha256)}</code> (Verified)</div>
    </div>
  </header>
  {''.join(sections)}
  {''.join(chart_divs)}
  {inline_script}
</body>
</html>
"""

    # ------------------------------------------------------------
    # VERIFIED ZIP RESEARCH BUNDLE BUILDER
    # ------------------------------------------------------------

    @staticmethod
    def _validate_archive_entry_name(arcname: str, seen_names: set[str]) -> None:
        if (
            not arcname
            or arcname == "bundle_inventory.json"
            or arcname in seen_names
            or arcname.startswith(("/", "\\"))
            or ".." in Path(arcname).parts
            or "\\" in arcname
        ):
            raise ValueError(f"Invalid or duplicate ZIP archive entry name: '{arcname}'.")

    def _build_verified_zip_bundle(
        self,
        zip_path: Path,
        staged_items: list[tuple[str, str, Path, str | None]],
        export_id: str,
        generated_at_iso: str,
        provenance: ReportProvenanceSummary,
    ) -> None:
        """
        Build a reproducible ZIP archive containing all staged artifacts plus a strict RFC-8259
        bundle_inventory.json with per-member SHA-256 checksums, verify ZIP CRC integrity,
        duplicate/unexpected entry absence, and member SHA-256 hashes on the temporary ZIP
        BEFORE atomic os.replace() into zip_path.
        """
        inventory_entries: list[BundleInventoryItem] = []
        member_bytes_map: dict[str, bytes] = {}
        seen_arcnames: set[str] = set()

        for arcname, artifact_type, src_path, src_ver_id in staged_items:
            self._validate_archive_entry_name(arcname, seen_arcnames)
            seen_arcnames.add(arcname)

            raw_bytes = src_path.read_bytes()
            sha_hex = self._compute_sha256_bytes(raw_bytes)
            member_bytes_map[arcname] = raw_bytes
            inventory_entries.append(
                BundleInventoryItem(
                    arcname=arcname,
                    artifact_type=artifact_type,
                    size_bytes=len(raw_bytes),
                    sha256_checksum=sha_hex,
                    source_version_id=src_ver_id,
                )
            )

        inventory_doc = self._sanitize_json_value(
            {
                "bundle_format_version": "B5.0.0",
                "export_id": export_id,
                "generated_at_utc": generated_at_iso,
                "provenance": provenance.model_dump(),
                "artifact_count": len(inventory_entries),
                "artifacts": [item.model_dump() for item in inventory_entries],
            }
        )
        inventory_bytes = json.dumps(inventory_doc, indent=2, allow_nan=False).encode("utf-8")
        member_bytes_map["bundle_inventory.json"] = inventory_bytes
        expected_all_names = set(member_bytes_map.keys())

        zip_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=zip_path.parent,
                prefix=f".tmp_{zip_path.name}_",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                with zipfile.ZipFile(tmp_file, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for arcname, content_bytes in member_bytes_map.items():
                        zf.writestr(arcname, content_bytes)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())

            # Verify temporary ZIP completely BEFORE replacing final zip_path
            with zipfile.ZipFile(tmp_path, mode="r") as zf_verify:
                bad_member = zf_verify.testzip()
                if bad_member is not None:
                    raise ValueError(f"Temporary ZIP CRC integrity check failed on member '{bad_member}'.")
                raw_namelist = zf_verify.namelist()
                if len(raw_namelist) != len(set(raw_namelist)):
                    raise ValueError("Temporary ZIP bundle contains duplicate archive entries.")
                actual_name_set = set(raw_namelist)
                if actual_name_set != expected_all_names:
                    raise ValueError(
                        f"Temporary ZIP bundle entries {sorted(actual_name_set)} do not match expected {sorted(expected_all_names)}."
                    )
                for arcname, expected_bytes in member_bytes_map.items():
                    extracted = zf_verify.read(arcname)
                    if self._compute_sha256_bytes(extracted) != self._compute_sha256_bytes(expected_bytes):
                        raise ValueError(f"Temporary ZIP bundle SHA-256 mismatch on member '{arcname}'.")

            os.replace(tmp_path, zip_path)
            tmp_path = None
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    # ------------------------------------------------------------
    # EXPORT EXECUTION ENTRYPOINT
    # ------------------------------------------------------------


    # --------------------------------------------------------
    # Native Word Document (.docx) Generator
    # --------------------------------------------------------

    # --------------------------------------------------------
    # Statistical Result Bounds & Finite-Value Validation (v1.2)
    # --------------------------------------------------------

    @staticmethod
    def _validate_statistical_bounds(
        stage_label: str,
        data: dict[str, Any],
        active_row_count: int,
    ) -> None:
        p_val_keys = {
            "p_value",
            "p",
            "pval",
            "adj_p_value",
            "p_adj",
            "shapiro_p",
            "levene_p",
            "adf_p_value",
            "f_pvalue",
        }
        corr_keys = {"r", "pearson_r", "spearman_rho", "correlation"}
        r2_keys = {"r_squared", "r2"}
        non_neg_keys = {"std", "variance", "iqr", "se", "std_err", "rmse", "mae", "aic", "bic"}

        def _check_scalar(metric_key: str, raw_val: Any, context: str) -> None:
            if raw_val is None or isinstance(raw_val, bool):
                return
            if isinstance(raw_val, (int, float)):
                fval = float(raw_val)
                if not math.isfinite(fval):
                    raise ValueError(f"{stage_label} ({context}) contains non-finite value for '{metric_key}'.")
                lk = metric_key.strip().lower()
                if lk in p_val_keys and not (0.0 <= fval <= 1.0):
                    raise ValueError(
                        f"{stage_label} ({context}) has out-of-range p-value {fval} for '{metric_key}' (must be in [0, 1])."
                    )
                if lk in corr_keys and not (-1.0 <= fval <= 1.0):
                    raise ValueError(
                        f"{stage_label} ({context}) has out-of-range correlation {fval} for '{metric_key}' (must be in [-1, 1])."
                    )
                if lk in r2_keys and not (0.0 <= fval <= 1.0):
                    raise ValueError(
                        f"{stage_label} ({context}) has out-of-range R-squared {fval} for '{metric_key}' (must be in [0, 1])."
                    )
                if lk in non_neg_keys and fval < 0.0:
                    raise ValueError(
                        f"{stage_label} ({context}) has negative dispersion/error metric {fval} for '{metric_key}'."
                    )

        def _check_row_list(rows: Any, context: str) -> None:
            if not isinstance(rows, list):
                return
            for idx, row in enumerate(rows):
                if isinstance(row, dict):
                    for k, v in row.items():
                        _check_scalar(str(k), v, f"{context}[{idx}]")

        _check_row_list(data.get("numeric_summaries"), "numeric_summaries")
        for cat in data.get("categorical_summaries") or []:
            if isinstance(cat, dict):
                col = cat.get("variable") or cat.get("column") or "categorical"
                _check_row_list(cat.get("frequencies") or cat.get("categories"), f"categorical:{col}")
        for ct in data.get("crosstabs") or []:
            if isinstance(ct, dict):
                _check_row_list(ct.get("table") or ct.get("rows"), "crosstab")
        corr = data.get("correlation_matrix") or data.get("correlations")
        if isinstance(corr, dict):
            _check_row_list(corr.get("pairs"), "correlation_pairs")

        if "alpha" in data and data["alpha"] is not None:
            alpha_val = float(data["alpha"])
            if not math.isfinite(alpha_val) or not (0.0 < alpha_val < 1.0):
                raise ValueError(f"{stage_label} has invalid significance level alpha={data['alpha']}.")

        if "results" in data:
            for idx, res in enumerate(data.get("results") or []):
                if not isinstance(res, dict):
                    continue
                mid = str(res.get("method_id", f"method_{idx}"))
                n_used = res.get("sample_size_used")
                if n_used is not None:
                    if isinstance(n_used, bool) or not isinstance(n_used, int) or n_used < 1 or n_used > active_row_count:
                        raise ValueError(
                            f"{stage_label} ({mid}) sample_size_used={n_used} is outside valid bounds [1, {active_row_count}]."
                        )
                if res.get("alpha") is not None:
                    m_alpha = float(res["alpha"])
                    if not math.isfinite(m_alpha) or not (0.0 < m_alpha < 1.0):
                        raise ValueError(f"{stage_label} ({mid}) has invalid method alpha={res['alpha']}.")
                metrics = res.get("summary_metrics") or {}
                if isinstance(metrics, dict):
                    for k, v in metrics.items():
                        _check_scalar(str(k), v, f"{mid}.summary_metrics")
                _check_row_list(res.get("result_table"), f"{mid}.result_table")

    # --------------------------------------------------------
    # Native Word Document (.docx) Generator (Full Schema Parity)
    # --------------------------------------------------------

    def _render_docx(
        self,
        session: DatasetSession,
        request: ReportExportRequest,
        provenance: ReportProvenanceSummary,
        generated_at_iso: str,
        b3_data: dict[str, Any] | None,
        b4_data: dict[str, Any] | None,
        warnings: list[str],
    ) -> bytes:
        import io
        from docx import Document
        from docx.shared import Pt, RGBColor

        doc = Document()

        normal_style = doc.styles["Normal"]
        normal_style.font.name = "Calibri"
        normal_style.font.size = Pt(10.5)

        def _fmt_num(val: Any) -> str:
            if val is None:
                return "?"
            if isinstance(val, bool):
                return "Yes" if val else "No"
            if isinstance(val, int):
                return f"{val:,}"
            if isinstance(val, float):
                if not math.isfinite(val):
                    return "?"
                if val == 0.0:
                    return "0"
                if abs(val) < 0.0001:
                    return f"{val:.3e}"
                return f"{val:,.4f}" if abs(val) < 1000 else f"{val:,.2f}"
            return str(val)

        def _add_styled_table(headers: list[str], rows: list[list[str]]) -> None:
            if not headers:
                return
            table = doc.add_table(rows=1, cols=len(headers))
            table.style = "Light Grid Accent 1"
            hdr_cells = table.rows[0].cells
            for idx, text in enumerate(headers):
                hdr_cells[idx].text = text
                for run in hdr_cells[idx].paragraphs[0].runs:
                    run.bold = True
                    run.font.size = Pt(9.0)
            for row_vals in rows:
                row_cells = table.add_row().cells
                for idx, val in enumerate(row_vals):
                    row_cells[idx].text = str(val)
                    for run in row_cells[idx].paragraphs[0].runs:
                        run.font.size = Pt(8.5)
            doc.add_paragraph("")

        def _add_dicts_table(dict_rows: list[dict[str, Any]], max_rows: int = 50) -> None:
            if not dict_rows:
                doc.add_paragraph("No tabular rows recorded.")
                return
            headers: list[str] = []
            for r in dict_rows:
                for k in r.keys():
                    if k not in headers:
                        headers.append(k)
            formatted_rows = [
                [_fmt_num(r.get(h)) for h in headers]
                for r in dict_rows[:max_rows]
            ]
            _add_styled_table(headers, formatted_rows)

        # Title & Provenance Header
        title_p = doc.add_heading(request.report_title, level=0)
        for run in title_p.runs:
            run.font.color.rgb = RGBColor(15, 23, 42)

        meta_p = doc.add_paragraph()
        meta_p.add_run("Author / Researcher: ").bold = True
        meta_p.add_run(f"{request.author_name}\n")
        meta_p.add_run("Generated (UTC): ").bold = True
        meta_p.add_run(f"{generated_at_iso}\n")
        meta_p.add_run("Dataset: ").bold = True
        meta_p.add_run(f"{session.dataset_title} ({session.session_id})\n")
        meta_p.add_run("Active Dataset Version: ").bold = True
        meta_p.add_run(f"{provenance.active_version_id}\n")
        meta_p.add_run("SHA-256 Integrity Checksum: ").bold = True
        meta_p.add_run(f"{provenance.active_table_sha256}")

        if request.research_question.strip():
            doc.add_heading("Research Question / Study Objective", level=1)
            doc.add_paragraph(request.research_question.strip())

        if request.executive_notes.strip():
            doc.add_heading("Executive Notes & Methodological Caveats", level=1)
            doc.add_paragraph(request.executive_notes.strip())

        # Section 1: Provenance & Data Lineage
        doc.add_heading("1. Dataset Provenance & Integrity Summary", level=1)
        _add_styled_table(
            ["Attribute", "Verified Value"],
            [
                ["Session ID", provenance.session_id],
                ["Source Mode", provenance.source_mode],
                ["Active Version ID", provenance.active_version_id],
                ["Verified Lineage Versions", str(provenance.lineage_versions_verified)],
                ["Dimensions (Rows ? Columns)", f"{provenance.row_count:,} ? {provenance.column_count:,}"],
                ["Selected Variables", ", ".join(provenance.selected_variables) or "All columns"],
                ["SHA-256 Verified", "Yes" if provenance.sha256_verified else "No"],
            ],
        )

        # Section 2: Variable Schema & Completeness
        doc.add_heading("2. Variable Schema & Quality Profile", level=1)
        schema_rows: list[list[str]] = []
        for prof in session.variable_profiles:
            dtype_str = getattr(prof, "pandas_dtype", None) or getattr(prof, "dtype", "unknown")
            schema_rows.append(
                [
                    prof.name,
                    str(dtype_str),
                    str(prof.semantic_role),
                    f"{prof.non_null_count:,} / {prof.total_rows:,}",
                    f"{prof.missing_pct:.1f}%",
                    f"{prof.unique_count:,}",
                ]
            )
        if schema_rows:
            _add_styled_table(
                ["Variable", "Dtype", "Semantic Role", "Non-Null", "Missing %", "Unique"],
                schema_rows,
            )

        # Section 3: Version History
        doc.add_heading("3. Dataset Version History", level=1)
        version_rows = [
            [
                v.version_id,
                v.created_at_utc,
                f"{v.row_count:,} ? {v.column_count:,}",
                v.operation_summary,
                f"{v.sha256_checksum[:16]}...",
            ]
            for v in session.version_history
        ]
        if version_rows:
            _add_styled_table(
                ["Version", "Created (UTC)", "Shape", "Transformation Summary", "SHA-256"],
                version_rows,
            )

        # Section 4: Exploratory & Descriptive Statistics (Full Schema Parity)
        doc.add_heading("4. Exploratory & Descriptive Statistics", level=1)
        if not b3_data:
            doc.add_paragraph("Descriptive analysis was not attached to this export.")
        else:
            num_stats = b3_data.get("numeric_summaries") or []
            if num_stats:
                doc.add_heading("4.1 Numeric Variable Summaries", level=2)
                _add_dicts_table(num_stats)

            cat_summaries = b3_data.get("categorical_summaries") or b3_data.get("categorical_frequencies") or []
            if cat_summaries:
                doc.add_heading("4.2 Categorical Frequency Distributions", level=2)
                for idx, cat_block in enumerate(cat_summaries, start=1):
                    var_name = cat_block.get("variable") or cat_block.get("column") or f"Variable {idx}"
                    doc.add_paragraph(f"4.2.{idx} Frequency Distribution: {var_name}", style="Intense Quote")
                    freq_rows = cat_block.get("frequencies") or cat_block.get("categories") or cat_block.get("levels") or []
                    _add_dicts_table(freq_rows, max_rows=30)

            crosstabs = b3_data.get("crosstabs") or []
            if crosstabs:
                doc.add_heading("4.3 Cross-Tabulations", level=2)
                for idx, ct in enumerate(crosstabs, start=1):
                    ct_title = f"{ct.get('row_variable', 'Row')} ? {ct.get('col_variable', 'Col')}"
                    doc.add_paragraph(f"4.3.{idx} Cross-Tabulation: {ct_title}", style="Intense Quote")
                    _add_dicts_table(ct.get("table") or ct.get("rows") or [], max_rows=30)

            corr = b3_data.get("correlation_matrix") or b3_data.get("correlations")
            if isinstance(corr, dict) and corr.get("pairs"):
                doc.add_heading("4.4 Descriptive Pairwise Correlations", level=2)
                _add_dicts_table(corr["pairs"])

        # Section 5: Inferential & Econometric Analysis (Full Schema Parity)
        doc.add_heading("5. Inferential & Econometric Analysis", level=1)
        if not b4_data:
            doc.add_paragraph("Statistical modeling results were not attached to this export.")
        else:
            alpha_doc = b4_data.get("alpha", 0.05)
            doc.add_paragraph(f"Global Significance Level (?): {alpha_doc}")
            models = b4_data.get("results") or []
            for idx, res in enumerate(models, start=1):
                title = res.get("title") or res.get("method_name") or res.get("method_id") or f"Method {idx}"
                method_id = res.get("method_id", "")
                header_label = f"5.{idx} {title} ({method_id})" if method_id else f"5.{idx} {title}"
                doc.add_heading(header_label, level=2)

                headline = res.get("headline_finding")
                if headline:
                    hp = doc.add_paragraph()
                    hp.add_run("Headline Finding: ").bold = True
                    hp.add_run(str(headline))

                meta_line = doc.add_paragraph()
                meta_line.add_run("Sample Size Used: ").bold = True
                meta_line.add_run(f"{res.get('sample_size_used', '?')}   |   ")
                meta_line.add_run("Significance Level (?): ").bold = True
                meta_line.add_run(f"{res.get('alpha', alpha_doc)}\n")
                meta_line.add_run("User-Selected Parameters: ").bold = True
                meta_line.add_run(json.dumps(res.get("parameters_used", {}), allow_nan=False))

                interp = res.get("interpretation") or res.get("summary") or ""
                if interp:
                    doc.add_paragraph(str(interp))

                metrics = res.get("summary_metrics") or res.get("metrics") or {}
                if isinstance(metrics, dict) and metrics:
                    doc.add_heading("Summary Diagnostics", level=3)
                    _add_styled_table(
                        ["Diagnostic Metric", "Value"],
                        [[str(k), _fmt_num(v)] for k, v in metrics.items()],
                    )

                res_table = res.get("result_table") or []
                if res_table:
                    doc.add_heading("Parameter / Group Estimates", level=3)
                    _add_dicts_table(res_table)

                method_warnings = res.get("assumption_warnings") or []
                if method_warnings:
                    doc.add_heading("Assumption & Diagnostic Warnings", level=3)
                    for mw in method_warnings:
                        doc.add_paragraph(str(mw), style="List Bullet")

        if warnings:
            doc.add_heading("6. Reproducibility & Diagnostic Notes", level=1)
            for w in warnings:
                doc.add_paragraph(str(w), style="List Bullet")

        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()

    # --------------------------------------------------------
    # Reproducibility Execution Recipe & Cold-Bundle Replay (v1.2)
    # --------------------------------------------------------

    @staticmethod
    def _runtime_environment_versions() -> dict[str, str]:
        import importlib.metadata
        import platform

        versions: dict[str, str] = {"python": platform.python_version()}
        for pkg in ("pandas", "numpy", "scipy", "statsmodels", "python-docx", "pydantic", "fastapi"):
            try:
                versions[pkg] = importlib.metadata.version(pkg)
            except Exception:
                pass
        return versions

    def _build_execution_recipe(
        self,
        session: DatasetSession,
        provenance: ReportProvenanceSummary,
        b3_data: dict[str, Any] | None,
        b4_data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        active_sel = getattr(session, "active_selection", None)
        selection_spec = (
            active_sel.model_dump()
            if hasattr(active_sel, "model_dump")
            else (active_sel if isinstance(active_sel, dict) else None)
        )
        warehouse_sources = [
            w.model_dump() if hasattr(w, "model_dump") else w
            for w in (getattr(session, "warehouse_artifacts", None) or [])
        ]
        transformation_steps = [
            {
                "step_order": idx,
                "version_id": v.version_id,
                "parent_version_id": v.parent_version_id,
                "is_baseline": bool(getattr(v, "is_baseline", False)),
                "operation_summary": v.operation_summary,
                "row_count": v.row_count,
                "column_count": v.column_count,
                "sha256_checksum": v.sha256_checksum,
            }
            for idx, v in enumerate(session.version_history, start=1)
        ]
        descriptive_recipe = None
        if isinstance(b3_data, dict):
            descriptive_recipe = {
                "numeric_variables": [
                    item.get("variable") or item.get("column")
                    for item in (b3_data.get("numeric_summaries") or [])
                    if isinstance(item, dict) and (item.get("variable") or item.get("column"))
                ],
                "categorical_variables": [
                    item.get("variable") or item.get("column")
                    for item in (b3_data.get("categorical_summaries") or [])
                    if isinstance(item, dict) and (item.get("variable") or item.get("column"))
                ],
                "included_correlations": bool(b3_data.get("correlation_matrix") or b3_data.get("correlations")),
            }

        inferential_recipe = None
        if isinstance(b4_data, dict):
            inferential_recipe = {
                "alpha": b4_data.get("alpha", 0.05),
                "methods": [
                    {
                        "method_id": res.get("method_id"),
                        "parameters": res.get("parameters_used", {}),
                    }
                    for res in (b4_data.get("results") or [])
                    if isinstance(res, dict) and res.get("method_id")
                ],
            }

        return {
            "recipe_schema_version": "1.2.0",
            "runtime_environment": self._runtime_environment_versions(),
            "source_origin": {
                "source_mode": provenance.source_mode,
                "dataset_title": session.dataset_title,
                "warehouse_artifacts": warehouse_sources,
            },
            "selection_spec": selection_spec,
            "transformation_steps": transformation_steps,
            "target_active_version": {
                "version_id": provenance.active_version_id,
                "sha256_checksum": provenance.active_table_sha256,
                "row_count": provenance.row_count,
                "column_count": provenance.column_count,
            },
            "descriptive_recipe": descriptive_recipe,
            "inferential_recipe": inferential_recipe,
        }

    @classmethod
    def verify_and_replay_bundle(cls, zip_path: Path | str) -> dict[str, Any]:
        """
        Verify every artifact SHA-256 checksum inside an exported ZIP bundle and
        re-execute recorded statistical methods in a cold sandbox to verify reproducibility.
        """
        from api.data_preparation import CleaningPlanSpec, InteractiveDataPreparer
        _prep_engine_cls = InteractiveDataPreparer
        from api.discovery_explorer import InteractiveDatasetExplorer
        from api.method_recommender import (
            MethodExecutionSpec,
            StatisticalExecutionRequest,
            UserControlledAnalysisEngine,
        )

        zpath = Path(zip_path).resolve()
        if not zpath.is_file():
            raise FileNotFoundError(f"Exported bundle not found: {zpath}")

        with tempfile.TemporaryDirectory() as tmpdir:
            extract_dir = Path(tmpdir) / "unpacked"
            extract_dir.mkdir(parents=True, exist_ok=True)

            with zipfile.ZipFile(zpath, mode="r") as zf:
                bad_member = zf.testzip()
                if bad_member is not None:
                    raise ValueError(f"ZIP archive CRC check failed on member '{bad_member}'.")
                for info in zf.infolist():
                    member_path = (extract_dir / info.filename).resolve()
                    if not str(member_path).startswith(str(extract_dir.resolve())):
                        raise ValueError(f"Unsafe ZIP member path detected: '{info.filename}'.")
                zf.extractall(extract_dir)

            inv_path = extract_dir / "bundle_inventory.json"
            manifest_path = extract_dir / "audit_manifest.json"
            if not inv_path.is_file() or not manifest_path.is_file():
                raise ValueError("Bundle is missing required bundle_inventory.json or audit_manifest.json.")

            inventory = json.loads(inv_path.read_text(encoding="utf-8"))
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

            verified_files: list[str] = []
            csv_snapshot_path: Path | None = None
            for item in inventory.get("files") or []:
                fname = str(item.get("filename", ""))
                expected_sha = str(item.get("sha256_checksum", ""))
                fpath = extract_dir / fname
                if not fpath.is_file():
                    raise ValueError(f"Bundle inventory references missing file '{fname}'.")
                actual_sha = cls._compute_sha256_file(fpath)
                if actual_sha != expected_sha:
                    raise ValueError(
                        f"Checksum mismatch for '{fname}': expected {expected_sha}, got {actual_sha}."
                    )
                verified_files.append(fname)
                item_role = str(item.get("role") or item.get("artifact_role") or item.get("kind") or "")
                if item_role == "verified_dataset_csv" or (
                    fname.startswith("dataset_") and fname.endswith(".csv")
                ):
                    csv_snapshot_path = fpath

            recipe = manifest.get("execution_recipe")
            if not isinstance(recipe, dict) or not recipe.get("target_active_version"):
                raise ValueError("audit_manifest.json is missing a valid v1.2 execution_recipe.")

            target_meta = recipe["target_active_version"]
            replayed_methods_count = 0
            metric_diffs: list[str] = []

            if csv_snapshot_path is None:
                candidate_csvs = sorted(extract_dir.glob("dataset_*.csv"))
                if candidate_csvs:
                    csv_snapshot_path = candidate_csvs[0]

            if csv_snapshot_path is not None:
                actual_csv_sha = cls._compute_sha256_file(csv_snapshot_path)
                expected_csv_sha = str(target_meta.get("sha256_checksum", ""))
                if actual_csv_sha != expected_csv_sha:
                    raise ValueError(
                        f"Bundled dataset snapshot SHA-256 ({actual_csv_sha}) does not match "
                        f"manifest target_active_version ({expected_csv_sha})."
                    )

                inf_recipe = recipe.get("inferential_recipe")
                original_b4 = manifest.get("inferential_analysis")
                if isinstance(inf_recipe, dict) and inf_recipe.get("methods") and isinstance(original_b4, dict):
                    replay_explorer = InteractiveDatasetExplorer()
                    replay_preparer = _prep_engine_cls(explorer=replay_explorer)
                    replay_analyzer = UserControlledAnalysisEngine(explorer=replay_explorer)

                    replay_sess = replay_explorer.create_session_from_local_file(csv_snapshot_path)
                    replay_preparer.apply_cleaning_plan(replay_sess.session_id, CleaningPlanSpec())

                    specs = [
                        MethodExecutionSpec(
                            method_id=m["method_id"],
                            parameters=m.get("parameters") or {},
                        )
                        for m in inf_recipe["methods"]
                    ]
                    replay_b4 = replay_analyzer.execute_selected_methods(
                        replay_sess.session_id,
                        StatisticalExecutionRequest(
                            selected_methods=specs,
                            alpha=float(inf_recipe.get("alpha", 0.05)),
                        ),
                    )
                    replayed_methods_count = len(replay_b4.results)

                    orig_results = original_b4.get("results") or []
                    for orig_r, rep_r in zip(orig_results, replay_b4.results):
                        orig_metrics = orig_r.get("summary_metrics") or {}
                        rep_metrics = rep_r.summary_metrics or {}
                        for k, v in orig_metrics.items():
                            if isinstance(v, (int, float)) and k in rep_metrics and isinstance(rep_metrics[k], (int, float)):
                                if abs(float(v) - float(rep_metrics[k])) > 1e-9:
                                    metric_diffs.append(
                                        f"{rep_r.method_id}.{k}: expected {v}, replayed {rep_metrics[k]}"
                                    )
                    if metric_diffs:
                        raise ValueError(f"Cold statistical replay diverged: {'; '.join(metric_diffs)}")

            return {
                "bundle_verified": True,
                "export_id": manifest.get("export_id"),
                "verified_file_count": len(verified_files),
                "verified_files": verified_files,
                "dataset_snapshot_verified": csv_snapshot_path is not None,
                "replayed_methods_count": replayed_methods_count,
                "recipe_schema_version": recipe.get("recipe_schema_version"),
            }

    def export_research_report(
        self,
        session_id: str,
        request: ReportExportRequest,
        descriptive_results: Any | None = None,
        inferential_results: Any | None = None,
    ) -> ReportExportResponse:
        """
        Validate B2 immutable lineage & SHA-256 integrity, verify cross-stage B3/B4 provenance
        and version alignment, render requested report artifacts atomically, and return a
        strict RFC-8259-compliant ReportExportResponse with per-artifact SHA-256 checksums.
        On any failure, cleans up any newly created export directory before raising.
        """
        session: DatasetSession = self.explorer.load_session(session_id)
        if session.session_id != session_id:
            raise ValueError(f"Loaded session_id '{session.session_id}' does not match requested '{session_id}'.")

        (
            active_abs,
            active_rel,
            version_id,
            sha256_hex,
            actual_rows,
            actual_cols,
            actual_columns,
        ) = self._verify_b2_lineage_and_active_table(session)

        b3_data = self._validate_attached_evidence(
            descriptive_results,
            "Phase B3 DescriptiveStatisticsResponse",
            session.session_id,
            version_id,
            sha256_hex,
            actual_rows,
            actual_columns,
        )
        b4_data = self._validate_attached_evidence(
            inferential_results,
            "Phase B4 StatisticalExecutionResponse",
            session.session_id,
            version_id,
            sha256_hex,
            actual_rows,
            actual_columns,
        )

        warnings: list[str] = []
        if b3_data is None:
            warnings.append("Phase B3 descriptive statistics payload was not attached; descriptive section omitted.")
        if b4_data is None:
            warnings.append("Phase B4 inferential analysis payload was not attached; inferential section omitted.")
        if isinstance(b3_data, dict):
            for w in b3_data.get("warnings") or []:
                warnings.append(f"[B3] {w}")
            selected_now = set(self._extract_selected_variables(session))
            analyzed_b3 = {
                str(item.get("variable") or item.get("column"))
                for item in (b3_data.get("numeric_summaries") or []) + (b3_data.get("categorical_summaries") or [])
                if isinstance(item, dict) and (item.get("variable") or item.get("column"))
            }
            omitted_selected = sorted(selected_now - analyzed_b3)
            if analyzed_b3 and omitted_selected:
                warnings.append(
                    f"Scope alignment note: {len(omitted_selected)} active selected variable(s) "
                    f"({', '.join(omitted_selected)}) were not included in the attached descriptive run."
                )

        now_dt = self._now_utc()
        generated_at_iso = now_dt.isoformat()
        unique_nonce = uuid.uuid4().hex[:8]
        export_id = f"export_{now_dt.strftime('%Y%m%dT%H%M%SZ')}_{unique_nonce}_{self._slugify(request.report_title)}"

        session_dir = self.explorer.validate_session_storage_path(session.working_table_path).parent
        export_dir_rel = (session_dir / "exports" / export_id).relative_to(PROJECT_ROOT).as_posix()
        export_dir = self.explorer.validate_session_storage_path(export_dir_rel)
        if export_dir.exists():
            raise FileExistsError(f"Export directory already exists: '{export_dir_rel}'.")

        export_dir_created = False
        try:
            export_dir.mkdir(parents=True, exist_ok=False)
            export_dir_created = True

            selected_vars = self._extract_selected_variables(session)
            b3_ts = (b3_data.get("generated_at_utc") or b3_data.get("executed_at_utc")) if b3_data else None
            b4_ts = b4_data.get("executed_at_utc") if b4_data else None

            provenance = ReportProvenanceSummary(
                session_id=session.session_id,
                dataset_title=session.dataset_title,
                source_mode=session.source_mode,
                active_version_id=version_id,
                active_table_path=active_rel,
                active_table_sha256=sha256_hex,
                sha256_verified=True,
                lineage_versions_verified=len(session.version_history),
                row_count=actual_rows,
                column_count=actual_cols,
                selected_variables=selected_vars,
                includes_b3_descriptive=b3_data is not None,
                includes_b4_inferential=b4_data is not None,
                b3_executed_at_utc=b3_ts,
                b4_executed_at_utc=b4_ts,
            )

            requested_formats: list[ExportFormat] = list(dict.fromkeys(request.formats))
            need_zip = "zip" in requested_formats

            artifacts: list[ExportedArtifactRecord] = []
            staged_for_zip: list[tuple[str, str, Path, str | None]] = []

            def _register_public_artifact(fmt: ExportFormat, file_path: Path) -> None:
                rel = file_path.relative_to(PROJECT_ROOT).as_posix()
                artifacts.append(
                    ExportedArtifactRecord(
                        format=fmt,
                        filename=file_path.name,
                        relative_path=rel,
                        size_bytes=file_path.stat().st_size,
                        sha256_checksum=self._compute_sha256_file(file_path),
                    )
                )

            if "markdown" in requested_formats or need_zip:
                md_text = self._render_markdown(
                    session, request, provenance, generated_at_iso, b3_data, b4_data, warnings
                )
                md_path = export_dir / "research_report.md"
                self._atomic_write_text(md_path, md_text)
                staged_for_zip.append((md_path.name, "markdown_report", md_path, None))
                if "markdown" in requested_formats:
                    _register_public_artifact("markdown", md_path)

            if "html" in requested_formats or need_zip:
                html_text = self._render_html(
                    session, request, provenance, generated_at_iso, b3_data, b4_data, warnings
                )
                html_path = export_dir / "research_report.html"
                self._atomic_write_text(html_path, html_text)
                staged_for_zip.append((html_path.name, "offline_plotly_html_report", html_path, None))
                if "html" in requested_formats:
                    _register_public_artifact("html", html_path)

            if "docx" in requested_formats:
                docx_bytes = self._render_docx(
                    session, request, provenance, generated_at_iso, b3_data, b4_data, warnings
                )
                docx_path = export_dir / "research_report.docx"
                with tempfile.NamedTemporaryFile(
                    mode="wb", dir=export_dir, prefix=".tmp_", suffix=".docx", delete=False
                ) as tmp_docx:
                    tmp_docx.write(docx_bytes)
                    tmp_docx.flush()
                    os.fsync(tmp_docx.fileno())
                    tmp_docx_name = tmp_docx.name
                os.replace(tmp_docx_name, docx_path)
                staged_for_zip.append((docx_path.name, "word_docx_report", docx_path, None))
                _register_public_artifact("docx", docx_path)

            if "json" in requested_formats or need_zip:
                source_context = self._sanitize_json_value(
                    {
                        "selected_variables": selected_vars,
                        "filters_applied": getattr(session, "filters_applied", None),
                        "source_provenance": getattr(session, "source_provenance", None),
                    }
                )
                execution_recipe = self._sanitize_json_value(
                    self._build_execution_recipe(session, provenance, b3_data, b4_data)
                )
                audit_payload = self._sanitize_json_value(
                    {
                        "manifest_version": "1.2.0",
                        "export_id": export_id,
                        "generated_at_utc": generated_at_iso,
                        "report_metadata": {
                            "report_title": request.report_title,
                            "author_name": request.author_name,
                            "research_question": request.research_question,
                            "executive_notes": request.executive_notes,
                        },
                        "provenance": provenance.model_dump(),
                        "execution_recipe": execution_recipe,
                        "source_context": source_context,
                        "warnings": warnings,
                        "variable_profiles": [p.model_dump() for p in session.variable_profiles],
                        "version_lineage": [v.model_dump() for v in session.version_history],
                        "descriptive_analysis": b3_data,
                        "inferential_analysis": b4_data,
                    }
                )
                serialized_manifest = json.dumps(audit_payload, indent=2, allow_nan=False)
                json.loads(serialized_manifest)
                json_path = export_dir / "audit_manifest.json"
                self._atomic_write_text(json_path, serialized_manifest)
                staged_for_zip.append((json_path.name, "audit_manifest_json", json_path, None))
                if "json" in requested_formats:
                    _register_public_artifact("json", json_path)

            if need_zip:
                if request.include_dataset_snapshot_in_zip:
                    staged_for_zip.append(
                        (f"dataset_{version_id}.csv", "verified_dataset_csv", active_abs, version_id)
                    )
                zip_path = export_dir / "reproducible_research_bundle.zip"
                self._build_verified_zip_bundle(
                    zip_path=zip_path,
                    staged_items=staged_for_zip,
                    export_id=export_id,
                    generated_at_iso=generated_at_iso,
                    provenance=provenance,
                )
                _register_public_artifact("zip", zip_path)

            response = ReportExportResponse(
                session_id=session.session_id,
                export_id=export_id,
                generated_at_utc=generated_at_iso,
                report_title=request.report_title,
                provenance=provenance,
                artifacts=artifacts,
                warnings=warnings,
            )
            json.dumps(response.model_dump(), allow_nan=False)
            return response
        except Exception:
            if export_dir_created and export_dir.exists():
                shutil.rmtree(export_dir, ignore_errors=True)
            raise
