"""
DATA RESEARCH AND ANALYSIS AGENT
FastAPI Backend Service (api/main.py)

Integrates Stage A/B warehouse discovery & autonomous orchestration with the
verified Phase B1–B5 interactive research pipeline:
- B1 (api/discovery_explorer.py): Session creation, schema profiling, paginated preview
- B2 (api/data_preparation.py): Cleaning recommendations, approved plans, rollback
- B3 (api/descriptive_stats.py): Descriptive moments, frequencies, crosstabs, Plotly specs
- B4 (api/method_recommender.py): Method recommendations & user-selected inferential tests
- B5 (api/report_exporter.py): Reproducible Markdown/HTML/JSON/ZIP export & artifact streaming
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import time
import tempfile
import threading
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from dotenv import load_dotenv
from fastapi import (
    Body,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Path as ApiPath,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv()

from agent.orchestrator import PipelineResult, ResearchOrchestrator
from api.data_preparation import (
    CleaningPlanSpec,
    CleaningRecommendation,
    InteractiveDataPreparer,
    PreparationError,
    PreparationResult,
)
from api.descriptive_stats import (
    DescriptiveAnalysisRequest,
    DescriptiveAnalysisResult,
    DescriptiveStatsEngine,
)
from api.discovery_explorer import (
    DatasetPreviewPage,
    DatasetSession,
    DatasetVersionRecord,
    InteractiveDatasetExplorer,
    UserSelectionSpec,
)
from api.method_recommender import (
    MethodRecommendationResponse,
    StatisticalExecutionRequest,
    StatisticalExecutionResponse,
    UserControlledAnalysisEngine,
)
from api.report_exporter import (
    ExportFormat,
    ReportExportRequest,
    ReportProvenanceSummary,
    ReproducibleReportExporter,
)
from api.warehouses import (
    DiscoveryResponse,
    MultiWarehouseConnector,
    VerifiedDatasetArtifact,
    WarehouseDatasetOption,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPLOADS_DIR = PROJECT_ROOT / "data" / "raw" / "uploads"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

HTTP_422_STATUS: int = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)

ALLOWED_SESSION_UPLOAD_EXTENSIONS: frozenset[str] = frozenset({".csv", ".xlsx", ".xls"})
MAX_UPLOAD_BYTES: int = 50 * 1024 * 1024  # 50 MB hard cap
UPLOAD_CHUNK_BYTES: int = 65536

_SESSION_ID_RE = re.compile(r"^sess_[A-Za-z0-9_-]{4,128}$")
_VERSION_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{4,160}$")
_ARTIFACT_ID_RE = re.compile(
    r"^(export_[0-9]{8}T[0-9]{6}Z_[0-9a-f]{8}_[a-z0-9_-]{1,120})__(markdown|html|docx|json|zip)$"
)
_SAFE_FILENAME_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")

_FORMAT_SPECS: dict[ExportFormat, tuple[str, str]] = {
    "markdown": ("research_report.md", "text/markdown; charset=utf-8"),
    "html": ("research_report.html", "text/html; charset=utf-8"),
    "docx": ("research_report.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "json": ("audit_manifest.json", "application/json"),
    "zip": ("reproducible_research_bundle.zip", "application/zip"),
}


# ---------------------------------------------------------------------------
# Strict RFC-8259 JSON Serialization & Structured Error Envelope
# ---------------------------------------------------------------------------


def _sanitize_json_tree(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _sanitize_json_tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_tree(item) for item in value]
    return value


class StrictJSONResponse(Response):
    """HTTP JSON response enforcing RFC-8259 compliance (allow_nan=False)."""

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        sanitized = _sanitize_json_tree(content)
        return json.dumps(
            sanitized,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")


class ApiErrorDetail(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ApiDomainError(Exception):
    """Structured domain/HTTP error mapped centrally to RFC-8259 JSON."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


# ---------------------------------------------------------------------------
# Request / Response Contracts (Reusing B1–B5 Schemas)
# ---------------------------------------------------------------------------


class WarehouseDiscoverRequest(BaseModel):
    topic: str
    country_iso3: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class WarehouseAnalyzeSelectedRequest(BaseModel):
    research_question: str
    selected_candidates: list[WarehouseDatasetOption] = Field(min_length=1)


class AutonomousResearchRequest(BaseModel):
    research_question: str
    use_multi_warehouse: bool = True
    country_iso3: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class CreateWarehouseSessionRequest(BaseModel):
    selected_candidates: list[WarehouseDatasetOption] = Field(min_length=1)
    custom_title: str | None = None


class RollbackVersionRequest(BaseModel):
    target_version_id: str = Field(..., min_length=4, max_length=160)


class SessionVersionsResponse(BaseModel):
    session_id: str
    current_version_id: str | None
    baseline_version_id: str | None
    total_versions: int
    versions: list[DatasetVersionRecord]


class ExportReportApiRequest(ReportExportRequest):
    """Extends ReportExportRequest with optional verified B3 and B4 evidence payloads."""

    descriptive_results: dict[str, Any] | None = None
    inferential_results: dict[str, Any] | None = None


class ApiExportedArtifactRecord(BaseModel):
    artifact_id: str
    format: ExportFormat
    filename: str
    size_bytes: int
    sha256_checksum: str
    download_url: str


class ApiReportExportResponse(BaseModel):
    session_id: str
    export_id: str
    generated_at_utc: str
    report_title: str
    provenance: ReportProvenanceSummary
    artifacts: list[ApiExportedArtifactRecord]
    warnings: list[str]


# ---------------------------------------------------------------------------
# Per-Session Concurrency Control & Shared Engine Container
# ---------------------------------------------------------------------------


class SessionLockManager:
    """Provides per-session reentrant locks to prevent conflicting concurrent mutations."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.RLock] = {}

    @contextmanager
    def lock(self, session_id: str) -> Iterator[None]:
        with self._guard:
            rlock = self._locks.get(session_id)
            if rlock is None:
                rlock = threading.RLock()
                self._locks[session_id] = rlock
        rlock.acquire()
        try:
            yield
        finally:
            rlock.release()


@dataclass
class BackendServices:
    explorer: InteractiveDatasetExplorer
    preparer: InteractiveDataPreparer
    descriptive_engine: DescriptiveStatsEngine
    analysis_engine: UserControlledAnalysisEngine
    exporter: ReproducibleReportExporter
    session_locks: SessionLockManager


def build_backend_services() -> BackendServices:
    explorer = InteractiveDatasetExplorer()
    preparer = InteractiveDataPreparer(explorer=explorer)
    descriptive_engine = DescriptiveStatsEngine(explorer=explorer)
    analysis_engine = UserControlledAnalysisEngine(explorer=explorer, preparer=preparer)
    exporter = ReproducibleReportExporter(explorer=explorer)
    return BackendServices(
        explorer=explorer,
        preparer=preparer,
        descriptive_engine=descriptive_engine,
        analysis_engine=analysis_engine,
        exporter=exporter,
        session_locks=SessionLockManager(),
    )


def get_services(request: Request) -> BackendServices:
    services: BackendServices | None = getattr(request.app.state, "services", None)
    if services is None:
        services = build_backend_services()
        request.app.state.services = services
    return services


# ---------------------------------------------------------------------------
# Security, Upload Sanitization & Payload Normalization Helpers
# ---------------------------------------------------------------------------


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_session_id(session_id: str) -> str:
    if not _SESSION_ID_RE.match(session_id):
        raise ApiDomainError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_SESSION_ID",
            message="Malformed session_id parameter.",
        )
    return session_id



# ============================================================
# SECURITY HARDENING CONTROLS (v1.2 Priority 4)
# ============================================================

API_KEY_ENV_VAR = "RESEARCH_AGENT_API_KEY"
ALLOWED_ORIGINS_ENV_VAR = "ALLOWED_ORIGINS"
RATE_LIMIT_ENV_VAR = "API_RATE_LIMIT_PER_MINUTE"

_PUBLIC_PATHS: frozenset[str] = frozenset({
    "/health",
    "/api/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/auth/register",
    "/api/auth/register",
    "/auth/login",
    "/api/auth/login",
    "/auth/google/start",
    "/api/auth/google/start",
    "/auth/google/callback",
    "/api/auth/google/callback",
})

_BEARER_TOKEN_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{4,}")
_KV_SECRET_RE = re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9._\-]{4,}")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\.*?(?:\.[A-Za-z0-9]{1,8})(?=$|[\s,;:)\]])")
_POSIX_PATH_RE = re.compile(r"/(?:home|root|var|tmp|opt)/[^\s'\"]+")


@dataclass
class SecuritySettings:
    api_key: str = ""
    allowed_origins: list[str] = field(default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"])
    rate_limit_per_minute: int = 120


def _redact_sensitive_text(message: str) -> str:
    redacted = str(message or "")
    redacted = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _KV_SECRET_RE.sub("[REDACTED]", redacted)
    redacted = _WIN_PATH_RE.sub("[REDACTED_PATH]", redacted)
    redacted = _POSIX_PATH_RE.sub("[REDACTED_PATH]", redacted)
    return redacted


def _redact_sensitive_details(value: Any) -> Any:
    if isinstance(value, str):
        return _redact_sensitive_text(value)
    if isinstance(value, list):
        return [_redact_sensitive_details(item) for item in value]
    if isinstance(value, tuple):
        return [_redact_sensitive_details(item) for item in value]
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if any(tok in key_str.lower() for tok in ("token", "secret", "password", "api_key", "apikey", "authorization")):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = _redact_sensitive_details(v)
        return sanitized
    return value


def _parse_allowed_origins(raw_origins: str | list[str] | None) -> list[str]:
    if isinstance(raw_origins, list):
        cleaned = [str(o).strip() for o in raw_origins if str(o).strip()]
        return cleaned or ["http://localhost:3000", "http://127.0.0.1:3000"]
    raw_str = os.getenv(ALLOWED_ORIGINS_ENV_VAR, "http://localhost:3000,http://127.0.0.1:3000") if raw_origins is None else str(raw_origins)
    cleaned = [o.strip() for o in raw_str.split(",") if o.strip()]
    return cleaned or ["http://localhost:3000", "http://127.0.0.1:3000"]


def _parse_rate_limit_per_minute(raw_limit: int | str | None) -> int:
    source = os.getenv(RATE_LIMIT_ENV_VAR, "120") if raw_limit is None else raw_limit
    try:
        return max(1, int(str(source).strip()))
    except ValueError:
        return 120


def resolve_security_settings(
    api_key: str | None = None,
    allowed_origins: str | list[str] | None = None,
    rate_limit_per_minute: int | str | None = None,
) -> SecuritySettings:
    resolved_key = os.getenv(API_KEY_ENV_VAR, "").strip() if api_key is None else api_key.strip()
    return SecuritySettings(
        api_key=resolved_key,
        allowed_origins=_parse_allowed_origins(allowed_origins),
        rate_limit_per_minute=_parse_rate_limit_per_minute(rate_limit_per_minute),
    )


class _SlidingWindowRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def check(self, client_key: str, limit_per_minute: int, now_ts: float) -> tuple[bool, int]:
        window_seconds = 60.0
        with self._lock:
            q = self._hits[client_key]
            while q and (now_ts - q[0]) >= window_seconds:
                q.popleft()
            if len(q) >= limit_per_minute:
                retry_after = max(1, int(math.ceil(window_seconds - (now_ts - q[0]))))
                return False, retry_after
            q.append(now_ts)
            return True, 0


def _verify_upload_magic_bytes(raw_bytes: bytes, ext: str) -> None:
    if not raw_bytes:
        raise ApiDomainError(
            status_code=HTTP_422_STATUS,
            code="EMPTY_UPLOAD",
            message="Uploaded file is empty.",
        )

    normalized_ext = ext.lower()
    if normalized_ext == ".xlsx":
        if not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            raise ApiDomainError(
                status_code=HTTP_422_STATUS,
                code="INVALID_FILE_SIGNATURE",
                message="File signature does not match an XLSX (ZIP/OOXML) workbook.",
            )
    elif normalized_ext == ".xls":
        if not raw_bytes.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise ApiDomainError(
                status_code=HTTP_422_STATUS,
                code="INVALID_FILE_SIGNATURE",
                message="File signature does not match an XLS (OLE2 compound) spreadsheet.",
            )
    elif normalized_ext == ".csv":
        if b"\x00" in raw_bytes:
            raise ApiDomainError(
                status_code=HTTP_422_STATUS,
                code="INVALID_FILE_SIGNATURE",
                message="Binary NUL bytes detected in CSV upload.",
            )
        try:
            raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ApiDomainError(
                status_code=HTTP_422_STATUS,
                code="INVALID_FILE_ENCODING",
                message="CSV upload must be valid UTF-8 text.",
            ) from exc


def _sanitize_upload_filename(
    raw_filename: str | None,
    allowed_extensions: frozenset[str] = ALLOWED_SESSION_UPLOAD_EXTENSIONS,
) -> tuple[str, str]:
    """Validate and sanitize an uploaded filename against traversal and unsupported types."""
    if not raw_filename or "\x00" in raw_filename:
        raise ApiDomainError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_FILENAME",
            message="Uploaded file must include a valid filename.",
        )

    if "/" in raw_filename or "\\" in raw_filename:
        basename = Path(raw_filename.replace("\\", "/")).name
        if basename != raw_filename:
            raise ApiDomainError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="UNSAFE_FILENAME",
                message="Filename must not contain directory traversal or path separators.",
            )

    basename = Path(raw_filename).name.strip()
    if not basename or basename in {".", ".."}:
        raise ApiDomainError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_FILENAME",
            message="Uploaded filename is empty or invalid.",
        )

    suffix = Path(basename).suffix.lower()
    if suffix not in allowed_extensions:
        raise ApiDomainError(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            code="UNSUPPORTED_FILE_TYPE",
            message=f"Unsupported file format '{suffix or 'none'}'. Allowed formats: {', '.join(sorted(allowed_extensions))}.",
            details={"allowed_extensions": sorted(allowed_extensions)},
        )

    stem = Path(basename).stem
    safe_stem = _SAFE_FILENAME_CHARS_RE.sub("_", stem).strip("._-") or "uploaded_dataset"
    safe_stem = safe_stem[:100]
    return f"{safe_stem}{suffix}", suffix


def _parse_sheet_name(raw_sheet: str | None) -> str | int:
    if raw_sheet is None or not raw_sheet.strip():
        return 0
    cleaned = raw_sheet.strip()
    if cleaned.isdigit():
        return int(cleaned)
    return cleaned


def _compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    serialized = json.dumps(_sanitize_json_tree(payload), indent=2, allow_nan=False)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_api_", suffix=".json", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(serialized)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _normalize_b3_payload_for_exporter(raw_b3: dict[str, Any] | None) -> dict[str, Any] | None:
    """
    Adapt DescriptiveAnalysisResult (B3) provenance/summary keys to the B5 exporter
    envelope while preserving every column reference and checksum field for validation.
    """
    if raw_b3 is None:
        return None
    normalized = copy.deepcopy(raw_b3)
    prov = normalized.get("provenance")
    if isinstance(prov, dict) and "row_count_loaded" not in prov and "row_count_analyzed" in prov:
        prov["row_count_loaded"] = prov["row_count_analyzed"]

    if "categorical_summaries" not in normalized and isinstance(normalized.get("frequency_tables"), list):
        cat_summaries: list[dict[str, Any]] = []
        for ft in normalized["frequency_tables"]:
            if isinstance(ft, dict):
                cat_summaries.append(
                    {
                        "variable": ft.get("column"),
                        "frequencies": [
                            {
                                "Category": row.get("category"),
                                "Count": row.get("count"),
                                "Pct": row.get("pct"),
                            }
                            for row in (ft.get("rows") or [])
                            if isinstance(row, dict)
                        ],
                    }
                )
        normalized["categorical_summaries"] = cat_summaries

    if "crosstabs" not in normalized and isinstance(normalized.get("crosstab"), dict):
        normalized["crosstabs"] = [normalized["crosstab"]]

    if "correlation_matrix" not in normalized:
        corr = normalized.get("pearson_correlation") or normalized.get("spearman_correlation")
        if isinstance(corr, dict):
            normalized["correlation_matrix"] = corr

    return normalized


def _classify_domain_exception(exc: Exception) -> ApiDomainError:
    if isinstance(exc, ApiDomainError):
        return exc

    if isinstance(exc, PreparationError):
        status_code = (
            status.HTTP_409_CONFLICT
            if exc.category == "ConcurrencyError"
            else HTTP_422_STATUS
        )
        return ApiDomainError(
            status_code=status_code,
            code=exc.category.upper(),
            message=exc.message,
            details={"category": exc.category, "message": exc.message},
        )

    msg = str(exc)
    lower = msg.lower()

    if isinstance(exc, FileNotFoundError) or (
        "session" in lower and ("not found" in lower or "does not exist" in lower or "no such file" in lower)
    ):
        return ApiDomainError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message=msg or "Requested resource was not found.",
        )

    integrity_markers = (
        "sha-256",
        "sha256",
        "checksum",
        "tamper",
        "integrity",
        "no b2 version",
        "unversioned",
        "version_history is empty",
        "provenance",
        "does not match active",
        "version mismatch",
    )
    if any(marker in lower for marker in integrity_markers):
        return ApiDomainError(
            status_code=status.HTTP_409_CONFLICT,
            code="INTEGRITY_OR_PROVENANCE_CONFLICT",
            message=msg,
        )

    if isinstance(exc, ValueError):
        return ApiDomainError(
            status_code=HTTP_422_STATUS,
            code="VALIDATION_ERROR",
            message=msg,
        )

    return ApiDomainError(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        code="INTERNAL_SERVER_ERROR",
        message="An unexpected internal server error occurred.",
    )


async def _ingest_uploaded_session(
    file: UploadFile,
    dataset_title: str | None,
    sheet_name: str | None,
    services: BackendServices,
) -> DatasetSession:
    safe_filename, _suffix = _sanitize_upload_filename(file.filename)
    parsed_sheet = _parse_sheet_name(sheet_name)
    clean_title = dataset_title.strip() if dataset_title and dataset_title.strip() else None

    try:
        with tempfile.TemporaryDirectory(prefix="dra_upload_") as tmpdir:
            staged_path = Path(tmpdir) / safe_filename
            total_bytes = 0
            with staged_path.open("wb") as out_f:
                while True:
                    chunk = await file.read(UPLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        raise ApiDomainError(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            code="UPLOAD_TOO_LARGE",
                            message=f"Uploaded file exceeds maximum allowed size of {MAX_UPLOAD_BYTES} bytes.",
                        )
                    out_f.write(chunk)

            if total_bytes == 0:
                raise ApiDomainError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    code="EMPTY_UPLOAD",
                    message="Uploaded file is empty (0 bytes).",
                )

            _verify_upload_magic_bytes(staged_path.read_bytes(), _suffix)

            return services.explorer.create_session_from_local_file(
                file_path=staged_path,
                dataset_title=clean_title,
                sheet_name=parsed_sheet,
            )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc
    finally:
        await file.close()


# ---------------------------------------------------------------------------
# FastAPI Application & Centralized Exception Handlers
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.services = build_backend_services()
    try:
        yield
    finally:
        store = getattr(app.state, "auth_store", None)
        if store is not None and hasattr(store, "close"):
            store.close()
        if auth_store is not store and hasattr(auth_store, "close"):
            auth_store.close()


app = FastAPI(
    title="Statyra ? Reproducible Data Research Platform",
    description="Reproducible data research and statistical analysis platform. Created by Dorathy Dominic.",
    version="1.2.0",
    default_response_class=StrictJSONResponse,
    lifespan=lifespan,
)
from api.auth_service import (AuthStore, issue_access_token, issue_oauth_state, verify_access_token, verify_oauth_state)

auth_store = AuthStore()
auth_store.ensure_schema()
auth_store.import_legacy_users_if_empty()
app.state.auth_store = auth_store
app.state.security_settings = resolve_security_settings()
app.state.rate_limiter = _SlidingWindowRateLimiter()


@app.middleware("http")
async def enforce_security_policy(request: Request, call_next: Any) -> Any:
    path = request.url.path
    if request.method == "OPTIONS" or path in _PUBLIC_PATHS:
        return await call_next(request)

    active_settings: SecuritySettings = getattr(request.app.state, "security_settings", resolve_security_settings())
    active_limiter: _SlidingWindowRateLimiter = getattr(request.app.state, "rate_limiter", _SlidingWindowRateLimiter())
    client_ip = request.client.host if request.client else "unknown"

    allowed, retry_after = active_limiter.check(
        client_ip,
        active_settings.rate_limit_per_minute,
        time.monotonic(),
    )
    if not allowed:
        return StrictJSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={
                "error": {
                    "code": "RATE_LIMIT_EXCEEDED",
                    "message": "Too many requests; please retry after backoff.",
                    "details": {"retry_after_seconds": retry_after},
                }
            },
            headers={"Retry-After": str(retry_after)},
        )

    auth_header = request.headers.get("Authorization", "")
    parts = auth_header.split(" ", 1)
    provided_token = (
        parts[1].strip()
        if len(parts) == 2 and parts[0].lower() == "bearer"
        else ""
    )

    valid_service_key = (
        bool(provided_token)
        and bool(active_settings.api_key)
        and hmac.compare_digest(provided_token, active_settings.api_key)
    )

    if not valid_service_key:
        active_store: AuthStore = getattr(request.app.state, "auth_store", auth_store)
        claims = verify_access_token(provided_token) if provided_token else None

        valid_user_session = False
        if claims is not None:
            user_id = str(claims.get("sub") or "")
            if user_id and not active_store.is_token_revoked(provided_token):
                user = active_store.get_user_by_id(user_id)
                valid_user_session = user is not None and user.is_active

        must_authenticate = bool(active_settings.api_key)
        invalid_supplied_token = bool(provided_token) and not valid_user_session

        if must_authenticate and not valid_user_session:
            return StrictJSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={
                    "error": {
                        "code": "UNAUTHORIZED",
                        "message": "Valid active-user Bearer token or service key required.",
                    }
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

        if invalid_supplied_token:
            return StrictJSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={
                    "error": {
                        "code": "UNAUTHORIZED",
                        "message": "Invalid or inactive user session.",
                    }
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

    return await call_next(request)


# Register CORSMiddleware last so it sits outermost and applies to 401/429 responses too
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Request-ID"],
    expose_headers=["Content-Disposition", "X-Checksum-SHA256"],
)

# Serve generated charts, reports, and cleaned tables directly to the frontend
app.mount("/outputs", StaticFiles(directory=str(OUTPUTS_DIR)), name="outputs")


def create_app(
    api_key: str | None = None,
    allowed_origins: str | list[str] | None = None,
    rate_limit_per_minute: int | str | None = None,
) -> FastAPI:
    settings = resolve_security_settings(
        api_key=api_key,
        allowed_origins=allowed_origins,
        rate_limit_per_minute=rate_limit_per_minute,
    )
    app.state.security_settings = settings
    app.state.rate_limiter = _SlidingWindowRateLimiter()
    for mw in app.user_middleware:
        if mw.cls is CORSMiddleware:
            mw.kwargs["allow_origins"] = settings.allowed_origins
            mw.kwargs["allow_credentials"] = ("*" not in settings.allowed_origins)
    app.middleware_stack = app.build_middleware_stack()
    return app


@app.exception_handler(ApiDomainError)
async def handle_api_domain_error(_request: Request, exc: ApiDomainError) -> StrictJSONResponse:
    safe_msg = _redact_sensitive_text(exc.message)
    safe_details = _redact_sensitive_details(exc.details) if exc.details is not None else None
    return StrictJSONResponse(
        status_code=exc.status_code,
        content={
            "detail": safe_details if safe_details is not None else safe_msg,
            "error": ApiErrorDetail(
                code=exc.code,
                message=safe_msg,
                details=safe_details,
            ).model_dump(),
        },
    )


@app.exception_handler(RequestValidationError)
async def handle_request_validation_error(_request: Request, exc: RequestValidationError) -> StrictJSONResponse:
    sanitized_errors = [
        {
            "loc": [str(part) for part in err.get("loc", ())],
            "msg": str(err.get("msg", "")),
            "type": str(err.get("type", "")),
        }
        for err in exc.errors()
    ]
    return StrictJSONResponse(
        status_code=HTTP_422_STATUS,
        content={
            "detail": sanitized_errors,
            "error": ApiErrorDetail(
                code="REQUEST_VALIDATION_ERROR",
                message="Request parameters or payload failed schema validation.",
                details=sanitized_errors,
            ).model_dump(),
        },
    )


@app.exception_handler(HTTPException)
async def handle_http_exception(_request: Request, exc: HTTPException) -> StrictJSONResponse:
    return StrictJSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "error": ApiErrorDetail(
                code=f"HTTP_{exc.status_code}",
                message=str(exc.detail),
            ).model_dump(),
        },
    )


@app.exception_handler(Exception)
async def handle_unhandled_exception(_request: Request, exc: Exception) -> StrictJSONResponse:
    mapped = _classify_domain_exception(exc)
    return StrictJSONResponse(
        status_code=mapped.status_code,
        content={
            "detail": mapped.details if mapped.details is not None else mapped.message,
            "error": ApiErrorDetail(
                code=mapped.code,
                message=mapped.message,
                details=mapped.details,
            ).model_dump(),
        },
    )


# ============================================================
# SYSTEM HEALTH
# ============================================================




class RegisterAccountPayload(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=8, max_length=256)
    full_name: str = Field(default="", max_length=160)


class LoginAccountPayload(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=256)


@app.post("/auth/register", status_code=status.HTTP_201_CREATED, tags=["Account"])
@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED, tags=["Account"])
def auth_register(request: Request, payload: RegisterAccountPayload) -> dict[str, Any]:
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ApiDomainError(status_code=HTTP_422_STATUS, code="INVALID_EMAIL", message="Enter a valid email address.")
    store: AuthStore = getattr(request.app.state, "auth_store", auth_store)
    try:
        user = store.register_user(email=email, password=payload.password, full_name=payload.full_name)
    except ValueError as exc:
        raise ApiDomainError(status_code=status.HTTP_409_CONFLICT, code="ACCOUNT_EXISTS", message="An account with this email already exists.") from exc
    return {
        "access_token": issue_access_token(user.id, user.email),
        "token_type": "bearer",
        "user_id": user.id,
        "email": user.email,
        "full_name": user.full_name,
    }

@app.post("/auth/logout", tags=["Account"])
@app.post("/api/auth/logout", tags=["Account"])
def auth_logout(request: Request) -> dict[str, Any]:
    auth_header = request.headers.get("Authorization", "")
    parts = auth_header.split(" ", 1)
    token = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
    claims = verify_access_token(token) if token else None
    if not claims:
        raise ApiDomainError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="UNAUTHORIZED",
            message="Valid Bearer token required.",
        )
    store: AuthStore = getattr(request.app.state, "auth_store", auth_store)
    if store.is_token_revoked(token):
        raise ApiDomainError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="TOKEN_REVOKED",
            message="Session has already been revoked.",
        )
    exp_ts = int(claims.get("exp", int(time.time()) + 86_400))
    store.revoke_token(
        token=token,
        user_id=str(claims.get("sub") or "") or None,
        expires_at=datetime.fromtimestamp(exp_ts, tz=timezone.utc),
    )
    return {"status": "logged_out"}



@app.post("/auth/login", tags=["Account"])
@app.post("/api/auth/login", tags=["Account"])
def auth_login(request: Request, payload: LoginAccountPayload) -> dict[str, Any]:
    store: AuthStore = getattr(request.app.state, "auth_store", auth_store)
    user = store.authenticate_user(email=payload.email, password=payload.password)
    if user is None:
        raise ApiDomainError(status_code=status.HTTP_401_UNAUTHORIZED, code="INVALID_CREDENTIALS", message="Invalid email or password.")
    return {
        "access_token": issue_access_token(user.id, user.email),
        "token_type": "bearer",
        "user_id": user.id,
        "email": user.email,
        "full_name": user.full_name,
    }


@app.get("/auth/me", tags=["Account"])
@app.get("/api/auth/me", tags=["Account"])
def auth_me(request: Request) -> dict[str, Any]:
    auth_header = request.headers.get("Authorization", "")
    parts = auth_header.split(" ", 1)
    token = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
    claims = verify_access_token(token) if token else None
    store: AuthStore = getattr(request.app.state, "auth_store", auth_store)
    if not claims or store.is_token_revoked(token):
        raise ApiDomainError(status_code=status.HTTP_401_UNAUTHORIZED, code="UNAUTHORIZED", message="Sign in to view your account.")
    user = store.get_user_by_id(str(claims["sub"]))
    if user is None or not user.is_active:
        raise ApiDomainError(status_code=status.HTTP_401_UNAUTHORIZED, code="UNAUTHORIZED", message="Account is inactive or missing.")
    return {"user_id": user.id, "email": user.email, "full_name": user.full_name, "auth_provider": user.auth_provider}



def _google_oauth_config() -> tuple[str, str, str, str]:
    client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "http://127.0.0.1:8000/auth/google/callback").strip()
    frontend_redirect = os.getenv("FRONTEND_AUTH_REDIRECT_URL", "http://127.0.0.1:3000/auth/callback").strip()
    return client_id, client_secret, redirect_uri, frontend_redirect


def _exchange_google_code(code: str, client_id: str, client_secret: str, redirect_uri: str) -> dict[str, Any]:
    from urllib.parse import urlencode
    from urllib.request import Request as UrlRequest, urlopen

    token_body = urlencode(
        {
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    token_req = UrlRequest(
        "https://oauth2.googleapis.com/token",
        data=token_body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urlopen(token_req, timeout=15) as resp:
        token_data = json.loads(resp.read().decode("utf-8"))

    access_token = str(token_data.get("access_token") or "").strip()
    if not access_token:
        raise ApiDomainError(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="OAUTH_TOKEN_EXCHANGE_FAILED",
            message="Google OAuth token exchange did not return an access token.",
        )

    userinfo_req = UrlRequest(
        "https://openidconnect.googleapis.com/v1/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    with urlopen(userinfo_req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


@app.get("/auth/google/start", tags=["Account"])
@app.get("/api/auth/google/start", tags=["Account"])
def auth_google_start(redirect_to: str = "", mode: str = "redirect") -> Any:
    from urllib.parse import urlencode
    from fastapi.responses import RedirectResponse

    client_id, _, redirect_uri, _ = _google_oauth_config()
    if not client_id:
        raise ApiDomainError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="OAUTH_NOT_CONFIGURED",
            message="Google OAuth client ID is not configured.",
        )
    state = issue_oauth_state(redirect_to=redirect_to)
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
    )
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{query}"
    if mode == "json":
        return {"authorization_url": auth_url, "state": state}
    return RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)


@app.get("/auth/google/callback", tags=["Account"])
@app.get("/api/auth/google/callback", tags=["Account"])
def auth_google_callback(request: Request, code: str = "", state: str = "", error: str = "") -> Any:
    from urllib.parse import urlencode, urlparse, urlunparse
    from fastapi.responses import RedirectResponse

    if error:
        raise ApiDomainError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="OAUTH_ACCESS_DENIED",
            message="Google sign-in was cancelled or denied.",
        )
    state_claims = verify_oauth_state(state)
    if not state_claims or not code.strip():
        raise ApiDomainError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_OAUTH_STATE",
            message="Invalid or expired OAuth state parameter.",
        )

    client_id, client_secret, redirect_uri, frontend_redirect = _google_oauth_config()
    if not client_id or not client_secret:
        raise ApiDomainError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="OAUTH_NOT_CONFIGURED",
            message="Google OAuth credentials are not configured.",
        )

    profile = _exchange_google_code(code.strip(), client_id, client_secret, redirect_uri)
    sub = str(profile.get("sub") or "").strip()
    email = str(profile.get("email") or "").strip().lower()
    email_verified = bool(profile.get("email_verified"))
    full_name = str(profile.get("name") or "").strip()
    if not sub or not email or not email_verified:
        raise ApiDomainError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="UNVERIFIED_OAUTH_EMAIL",
            message="Google account email must be verified.",
        )

    store: AuthStore = getattr(request.app.state, "auth_store", auth_store)
    try:
        user = store.upsert_google_user(provider_subject=sub, email=email, full_name=full_name)
    except PermissionError as exc:
        raise ApiDomainError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="ACCOUNT_INACTIVE",
            message="Account is inactive.",
        ) from exc

    token = issue_access_token(user.id, user.email)
    parsed = urlparse(frontend_redirect)
    fragment = urlencode({"token": token, "provider": "google"})
    target_url = urlunparse(parsed._replace(fragment=fragment))
    return RedirectResponse(url=target_url, status_code=status.HTTP_302_FOUND)

@app.get("/health", tags=["System"])
@app.get("/api/health", tags=["System"])
def health_check(services: BackendServices = Depends(get_services)) -> dict[str, Any]:
    _ = (
        services.explorer,
        services.preparer,
        services.descriptive_engine,
        services.analysis_engine,
        services.exporter,
    )
    return {
        "status": "ok",
        "service": "data-research-agent",
        "timestamp_utc": _now_utc_iso(),
        "engines": {
            "discovery_explorer": "ready",
            "data_preparation": "ready",
            "descriptive_stats": "ready",
            "method_recommender": "ready",
            "report_exporter": "ready",
        },
    }


# ============================================================
# STAGE A/B: WAREHOUSE DISCOVERY & AUTONOMOUS ORCHESTRATION
# ============================================================


@app.post("/api/warehouses/discover", response_model=DiscoveryResponse, tags=["Warehouses & Orchestration"])
def discover_warehouses(payload: WarehouseDiscoverRequest) -> DiscoveryResponse:
    """Stage A/B: Discover, qualify, and rank datasets across official & institutional warehouses."""
    connector = MultiWarehouseConnector()
    return connector.discover(
        topic=payload.topic,
        country_iso3=payload.country_iso3,
        latitude=payload.latitude,
        longitude=payload.longitude,
    )


@app.post("/api/warehouses/fetch-and-verify", response_model=VerifiedDatasetArtifact, tags=["Warehouses & Orchestration"])
def fetch_and_verify_candidate(option: WarehouseDatasetOption) -> VerifiedDatasetArtifact:
    """Stage A/B: Retrieve raw bytes, verify SHA-256 checksum, and validate tabular structure."""
    connector = MultiWarehouseConnector()
    artifact = connector.fetch_and_verify(option)
    if artifact.retrieval_status != "retrieved_ok":
        raise HTTPException(status_code=HTTP_422_STATUS, detail=artifact.model_dump())
    return artifact


@app.post("/api/research/analyze-selected", response_model=PipelineResult, tags=["Warehouses & Orchestration"])
def analyze_selected_candidates(payload: WarehouseAnalyzeSelectedRequest) -> PipelineResult:
    """Stage B: Verify (and optionally merge) user-selected warehouse datasets, then run Stages 4–7."""
    orchestrator = ResearchOrchestrator()
    return orchestrator.run_with_selected_candidates(
        research_question=payload.research_question,
        selected_options=payload.selected_candidates,
    )


@app.post("/api/research/run", response_model=PipelineResult, tags=["Warehouses & Orchestration"])
def run_autonomous_research(payload: AutonomousResearchRequest) -> PipelineResult:
    """End-to-end 7-stage research pipeline with geography disambiguation & forensic provenance."""
    orchestrator = ResearchOrchestrator()
    return orchestrator.run(
        research_question=payload.research_question,
        use_multi_warehouse=payload.use_multi_warehouse,
        country_iso3=payload.country_iso3,
        latitude=payload.latitude,
        longitude=payload.longitude,
    )


@app.post("/api/research/upload-and-run", response_model=PipelineResult, tags=["Warehouses & Orchestration"])
async def upload_and_run_research(
    research_question: str = Form(...),
    file: UploadFile = File(...),
) -> PipelineResult:
    """Accept a user-uploaded CSV/TSV/XLSX/JSON file and execute the 7-stage analytical pipeline."""
    safe_basename, _ = _sanitize_upload_filename(
        file.filename,
        allowed_extensions=frozenset({".csv", ".tsv", ".xlsx", ".xls", ".json"}),
    )
    safe_name = f"{uuid.uuid4().hex[:8]}_{safe_basename}"
    saved_path = UPLOADS_DIR / safe_name
    try:
        with saved_path.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    finally:
        await file.close()

    orchestrator = ResearchOrchestrator()
    return orchestrator.run(
        research_question=research_question,
        local_file_path=saved_path,
    )


# ============================================================
# PHASE B1: INTERACTIVE DISCOVERY & EXPLORATION SESSIONS
# ============================================================


@app.post("/api/sessions/from-warehouse", response_model=DatasetSession, tags=["Sessions (B1)"])
def create_warehouse_session(
    payload: CreateWarehouseSessionRequest,
    services: BackendServices = Depends(get_services),
) -> DatasetSession:
    """Verify selected warehouse dataset(s) and initialize an interactive exploration session."""
    try:
        return services.explorer.create_session_from_warehouse(
            selected_options=payload.selected_candidates,
            custom_title=payload.custom_title,
        )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


@app.post(
    "/sessions",
    response_model=DatasetSession,
    status_code=status.HTTP_201_CREATED,
    tags=["Sessions (B1)"],
)
async def create_session(
    file: UploadFile = File(...),
    dataset_title: str | None = Form(default=None),
    sheet_name: str | None = Form(default=None),
    services: BackendServices = Depends(get_services),
) -> DatasetSession:
    """Preserve raw uploaded file bytes with SHA-256 and initialize an exploration session."""
    return await _ingest_uploaded_session(file, dataset_title, sheet_name, services)


@app.post("/api/sessions/from-upload", response_model=DatasetSession, tags=["Sessions (B1)"])
async def create_upload_session(
    file: UploadFile = File(...),
    dataset_title: str | None = Form(None),
    sheet_name: str = Form("0"),
    services: BackendServices = Depends(get_services),
) -> DatasetSession:
    """Backward-compatible upload endpoint initializing a B1 exploration session."""
    return await _ingest_uploaded_session(file, dataset_title, sheet_name, services)


@app.get("/sessions/{session_id}", response_model=DatasetSession, tags=["Sessions (B1)"])
@app.get("/api/sessions/{session_id}", response_model=DatasetSession, tags=["Sessions (B1)"])
def get_exploration_session(
    session_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> DatasetSession:
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            return services.explorer.load_session(sid)
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


@app.get("/sessions/{session_id}/preview", response_model=DatasetPreviewPage, tags=["Sessions (B1)"])
@app.get("/api/sessions/{session_id}/preview", response_model=DatasetPreviewPage, tags=["Sessions (B1)"])
def preview_session_table(
    session_id: str = ApiPath(...),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    services: BackendServices = Depends(get_services),
) -> DatasetPreviewPage:
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            return services.explorer.get_preview_page(session_id=sid, offset=offset, limit=limit)
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


@app.post("/sessions/{session_id}/select", response_model=DatasetSession, tags=["Sessions (B1)"])
@app.post("/api/sessions/{session_id}/select", response_model=DatasetSession, tags=["Sessions (B1)"])
def apply_session_selection(
    selection: UserSelectionSpec,
    session_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> DatasetSession:
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            return services.explorer.apply_user_selection(session_id=sid, selection=selection)
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


# ============================================================
# PHASE B2: USER-CONTROLLED DATA PREPARATION & VERSIONING
# ============================================================


@app.get("/sessions/{session_id}/versions", response_model=SessionVersionsResponse, tags=["Preparation & Lineage (B2)"])
@app.get("/api/sessions/{session_id}/versions", response_model=SessionVersionsResponse, tags=["Preparation & Lineage (B2)"])
def list_session_versions(
    session_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> SessionVersionsResponse:
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            session = services.explorer.load_session(sid)
            return SessionVersionsResponse(
                session_id=session.session_id,
                current_version_id=session.current_version_id,
                baseline_version_id=session.baseline_version_id,
                total_versions=len(session.version_history),
                versions=session.version_history,
            )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


@app.get("/sessions/{session_id}/prepare/recommend", response_model=CleaningRecommendation, tags=["Preparation & Lineage (B2)"])
@app.get("/api/sessions/{session_id}/prepare/recommend", response_model=CleaningRecommendation, tags=["Preparation & Lineage (B2)"])
def recommend_session_cleaning(
    session_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> CleaningRecommendation:
    """Propose evidence-grounded cleaning recommendations requiring explicit user approval."""
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            return services.preparer.recommend_cleaning_plan(sid)
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


@app.post("/sessions/{session_id}/prepare", response_model=PreparationResult, tags=["Preparation & Lineage (B2)"])
@app.post("/api/sessions/{session_id}/prepare/apply", response_model=PreparationResult, tags=["Preparation & Lineage (B2)"])
def apply_session_cleaning(
    plan: CleaningPlanSpec,
    session_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> PreparationResult:
    """Execute a user-approved cleaning plan atomically with immutable versioning."""
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            return services.preparer.apply_cleaning_plan(session_id=sid, plan=plan)
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


@app.post("/sessions/{session_id}/rollback", response_model=DatasetSession, tags=["Preparation & Lineage (B2)"])
@app.post("/api/sessions/{session_id}/prepare/rollback", response_model=DatasetSession, tags=["Preparation & Lineage (B2)"])
def rollback_session_version(
    payload: RollbackVersionRequest,
    session_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> DatasetSession:
    """Restore an earlier immutable dataset version without deleting transformation history."""
    sid = _validate_session_id(session_id)
    if not _VERSION_ID_RE.match(payload.target_version_id):
        raise ApiDomainError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_VERSION_ID",
            message="Malformed target_version_id.",
        )
    try:
        with services.session_locks.lock(sid):
            return services.preparer.rollback_to_version(
                session_id=sid,
                target_version_id=payload.target_version_id,
            )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


# ============================================================
# PHASE B3: DESCRIPTIVE STATISTICS & PLOTLY.JS SPECIFICATIONS
# ============================================================


@app.post("/sessions/{session_id}/descriptive", response_model=DescriptiveAnalysisResult, tags=["Descriptive Statistics (B3)"])
@app.post("/api/sessions/{session_id}/descriptive", response_model=DescriptiveAnalysisResult, tags=["Descriptive Statistics (B3)"])
def run_session_descriptive_stats(
    session_id: str = ApiPath(...),
    payload: DescriptiveAnalysisRequest | None = Body(default=None),
    services: BackendServices = Depends(get_services),
) -> DescriptiveAnalysisResult:
    """Generate numeric summaries, frequency tables, cross-tabulations, and Plotly.js specs."""
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            return services.descriptive_engine.analyze_session(
                session_id=sid,
                request=payload or DescriptiveAnalysisRequest(),
            )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


# ============================================================
# PHASE B4: METHOD RECOMMENDATIONS & USER-SELECTED ANALYSIS
# ============================================================


@app.get("/sessions/{session_id}/analysis/recommend", response_model=MethodRecommendationResponse, tags=["Inferential Analysis (B4)"])
@app.get("/api/sessions/{session_id}/analysis/recommend", response_model=MethodRecommendationResponse, tags=["Inferential Analysis (B4)"])
def recommend_session_methods(
    session_id: str = ApiPath(...),
    research_question: str = Query(default="", max_length=2000),
    services: BackendServices = Depends(get_services),
) -> MethodRecommendationResponse:
    """Recommend statistical methods based on variable profiles & research question without executing."""
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            return services.analysis_engine.recommend_methods(
                session_id=sid,
                research_question=research_question,
            )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


@app.post("/sessions/{session_id}/inferential", response_model=StatisticalExecutionResponse, tags=["Inferential Analysis (B4)"])
@app.post("/api/sessions/{session_id}/analysis/execute", response_model=StatisticalExecutionResponse, tags=["Inferential Analysis (B4)"])
def execute_session_methods(
    payload: StatisticalExecutionRequest,
    session_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> StatisticalExecutionResponse:
    """Execute strictly the user-selected statistical methods on the active dataset version."""
    sid = _validate_session_id(session_id)
    try:
        with services.session_locks.lock(sid):
            return services.analysis_engine.execute_selected_methods(
                session_id=sid,
                request=payload,
            )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


# ============================================================
# PHASE B5: REPRODUCIBLE REPORT EXPORT & STREAMED DOWNLOADS
# ============================================================


@app.post(
    "/sessions/{session_id}/export",
    response_model=ApiReportExportResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Report Export (B5)"],
)
@app.post(
    "/api/sessions/{session_id}/export",
    response_model=ApiReportExportResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Report Export (B5)"],
)
def export_session_report(
    request: Request,
    export_request: ExportReportApiRequest,
    session_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> ApiReportExportResponse:
    """Validate full B2 lineage + B3/B4 provenance and generate reproducible report artifacts."""
    sid = _validate_session_id(session_id)
    use_api_prefix = request.url.path.startswith("/api/")
    download_prefix = f"/api/sessions/{sid}/exports" if use_api_prefix else f"/sessions/{sid}/exports"

    base_req = ReportExportRequest(
        report_title=export_request.report_title,
        author_name=export_request.author_name,
        research_question=export_request.research_question,
        executive_notes=export_request.executive_notes,
        formats=export_request.formats,
        include_dataset_snapshot_in_zip=export_request.include_dataset_snapshot_in_zip,
    )
    normalized_b3 = _normalize_b3_payload_for_exporter(export_request.descriptive_results)

    try:
        with services.session_locks.lock(sid):
            raw_export = services.exporter.export_research_report(
                session_id=sid,
                request=base_req,
                descriptive_results=normalized_b3,
                inferential_results=export_request.inferential_results,
            )

            api_artifacts: list[ApiExportedArtifactRecord] = []
            index_entries: dict[str, dict[str, Any]] = {}
            for art in raw_export.artifacts:
                art_id = f"{raw_export.export_id}__{art.format}"
                api_artifacts.append(
                    ApiExportedArtifactRecord(
                        artifact_id=art_id,
                        format=art.format,
                        filename=art.filename,
                        size_bytes=art.size_bytes,
                        sha256_checksum=art.sha256_checksum,
                        download_url=f"{download_prefix}/{art_id}",
                    )
                )
                index_entries[art_id] = {
                    "format": art.format,
                    "filename": art.filename,
                    "size_bytes": art.size_bytes,
                    "sha256_checksum": art.sha256_checksum,
                }

            if raw_export.artifacts:
                first_abs = (PROJECT_ROOT / raw_export.artifacts[0].relative_path).resolve()
                export_dir = first_abs.parent
                _atomic_write_json(
                    export_dir / ".api_artifact_index.json",
                    {
                        "session_id": sid,
                        "export_id": raw_export.export_id,
                        "generated_at_utc": raw_export.generated_at_utc,
                        "artifacts": index_entries,
                    },
                )

            return ApiReportExportResponse(
                session_id=raw_export.session_id,
                export_id=raw_export.export_id,
                generated_at_utc=raw_export.generated_at_utc,
                report_title=raw_export.report_title,
                provenance=raw_export.provenance,
                artifacts=api_artifacts,
                warnings=raw_export.warnings,
            )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc


@app.get("/sessions/{session_id}/exports/{artifact_id}", tags=["Report Export (B5)"])
@app.get("/api/sessions/{session_id}/exports/{artifact_id}", tags=["Report Export (B5)"])
def download_exported_artifact(
    session_id: str = ApiPath(...),
    artifact_id: str = ApiPath(...),
    services: BackendServices = Depends(get_services),
) -> StreamingResponse:
    """Safely verify and stream a generated report artifact by session_id and artifact_id."""
    sid = _validate_session_id(session_id)
    match = _ARTIFACT_ID_RE.match(artifact_id)
    if not match:
        raise ApiDomainError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_ARTIFACT_ID",
            message="Malformed artifact_id parameter.",
        )

    export_id = match.group(1)
    fmt: ExportFormat = match.group(2)  # type: ignore[assignment]
    canonical_filename, media_type = _FORMAT_SPECS[fmt]

    try:
        with services.session_locks.lock(sid):
            session = services.explorer.load_session(sid)
            session_dir = services.explorer.validate_session_storage_path(
                session.working_table_path
            ).parent
            exports_root = (session_dir / "exports").resolve()
            export_dir = (exports_root / export_id).resolve()

            if not export_dir.is_relative_to(exports_root) or not export_dir.is_dir():
                raise ApiDomainError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ARTIFACT_NOT_FOUND",
                    message=f"Export artifact '{artifact_id}' was not found for session '{sid}'.",
                )

            index_path = (export_dir / ".api_artifact_index.json").resolve()
            if not index_path.is_relative_to(export_dir) or not index_path.is_file():
                raise ApiDomainError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ARTIFACT_NOT_FOUND",
                    message=f"Export artifact '{artifact_id}' was not found for session '{sid}'.",
                )

            index_data = json.loads(index_path.read_text(encoding="utf-8"))
            if index_data.get("session_id") != sid:
                raise ApiDomainError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ARTIFACT_NOT_FOUND",
                    message=f"Export artifact '{artifact_id}' does not belong to session '{sid}'.",
                )

            art_meta = (index_data.get("artifacts") or {}).get(artifact_id)
            if not isinstance(art_meta, dict):
                raise ApiDomainError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ARTIFACT_NOT_FOUND",
                    message=f"Export artifact '{artifact_id}' was not found.",
                )

            target_file = (export_dir / canonical_filename).resolve()
            if not target_file.is_relative_to(export_dir) or not target_file.is_file():
                raise ApiDomainError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ARTIFACT_NOT_FOUND",
                    message=f"Exported file for '{artifact_id}' is missing on disk.",
                )

            expected_sha = str(art_meta.get("sha256_checksum") or "")
            actual_sha = _compute_file_sha256(target_file)
            if expected_sha and actual_sha != expected_sha:
                raise ApiDomainError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ARTIFACT_CHECKSUM_MISMATCH",
                    message=f"SHA-256 verification failed for artifact '{artifact_id}'.",
                )

            file_size = target_file.stat().st_size

            def _stream_chunks(path: Path) -> Iterator[bytes]:
                with path.open("rb") as f:
                    while True:
                        chunk = f.read(65536)
                        if not chunk:
                            break
                        yield chunk

            headers = {
                "Content-Disposition": f'attachment; filename="{canonical_filename}"',
                "Content-Length": str(file_size),
                "X-Checksum-SHA256": actual_sha,
                "Cache-Control": "no-store",
            }
            return StreamingResponse(
                _stream_chunks(target_file),
                media_type=media_type,
                headers=headers,
            )
    except Exception as exc:
        raise _classify_domain_exception(exc) from exc