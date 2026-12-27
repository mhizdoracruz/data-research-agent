"""
DATA RESEARCH AND ANALYSIS AGENT
Dataset Retrieval & Portal Table Extraction Tool (agent/tools/dataset_download.py)

Responsibilities:
1. Iterate through ranked DatasetCandidate items in descending composite-score order.
2. Download direct tabular files (.csv, .xlsx, .xls, .tsv, .json) safely to data/raw/.
3. Extract structured HTML tables from statistical portal pages (e.g., CBN, NBS, World Bank)
   when a candidate URL points to an HTML page rather than a raw file link.
4. Sanitize filenames, prevent overwrites, and return a structured RetrievalResult
   with full source provenance.
"""

import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import httpx
import pandas as pd
from pydantic import BaseModel

from agent.tools.dataset_search import DatasetCandidate

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/json,text/html,*/*;q=0.8",
}


class RetrievalResult(BaseModel):
    """Provenance and storage outcome for a dataset retrieval attempt."""

    success: bool
    candidate_id: str
    provider: str
    credibility_tier: str
    source_url: str
    retrieval_method: Literal["direct_file_download", "html_table_extraction", "failed"]
    saved_file_path: str | None = None
    downloaded_at_utc: str
    rows_extracted: int | None = None
    columns_extracted: int | None = None
    error_message: str | None = None


class DatasetDownloader:
    """Retrieves tabular files or extracts HTML statistical tables from ranked candidates."""

    def __init__(self, raw_dir: Path = RAW_DATA_DIR, timeout_seconds: float = 20.0):
        self.raw_dir = Path(raw_dir)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout_seconds

    @staticmethod
    def _sanitize_filename(name: str, ext: str = ".csv") -> str:
        base = Path(name).stem
        cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", base).strip("._-")
        stem = (cleaned or "retrieved_dataset")[:70]
        return f"{stem}{ext}"

    def _resolve_non_colliding_path(self, filename: str) -> Path:
        candidate = self.raw_dir / filename
        if not candidate.exists():
            return candidate
        stem = candidate.stem
        suffix = candidate.suffix
        version = 2
        while True:
            versioned = self.raw_dir / f"{stem}_v{version}{suffix}"
            if not versioned.exists():
                return versioned
            version += 1

    @staticmethod
    def _infer_extension(url: str, content_type: str) -> str | None:
        path_lower = urlparse(url).path.lower()
        ct_lower = content_type.lower()

        for ext in (".csv", ".xlsx", ".xls", ".tsv", ".json"):
            if path_lower.endswith(ext):
                return ext

        if "text/csv" in ct_lower or "application/csv" in ct_lower:
            return ".csv"
        if "spreadsheetml" in ct_lower or "ms-excel" in ct_lower:
            return ".xlsx"
        if "tab-separated-values" in ct_lower:
            return ".tsv"
        if "application/json" in ct_lower:
            return ".json"
        return None

    @staticmethod
    def _select_best_html_table(tables: list[pd.DataFrame]) -> pd.DataFrame | None:
        """Pick the largest non-trivial statistical table (>= 4 rows, >= 2 columns)."""
        valid_tables = [
            tbl.dropna(how="all").dropna(axis=1, how="all")
            for tbl in tables
            if tbl.shape[0] >= 4 and tbl.shape[1] >= 2
        ]
        if not valid_tables:
            return None
        valid_tables.sort(key=lambda t: t.shape[0] * t.shape[1], reverse=True)
        return valid_tables[0]

    def retrieve_candidate(self, candidate: DatasetCandidate) -> RetrievalResult:
        """Attempt to download a direct file or extract a statistical HTML table from a candidate."""
        timestamp = datetime.now(timezone.utc).isoformat()

        if candidate.is_noise_domain:
            return RetrievalResult(
                success=False,
                candidate_id=candidate.candidate_id,
                provider=candidate.provider,
                credibility_tier=candidate.credibility_tier,
                source_url=candidate.url,
                retrieval_method="failed",
                downloaded_at_utc=timestamp,
                error_message="Skipped social media / low-data-value domain.",
            )

        try:
            with httpx.Client(
                headers=DEFAULT_HEADERS,
                follow_redirects=True,
                timeout=self.timeout,
            ) as client:
                resp = client.get(candidate.url)
                resp.raise_for_status()
        except Exception as exc:
            return RetrievalResult(
                success=False,
                candidate_id=candidate.candidate_id,
                provider=candidate.provider,
                credibility_tier=candidate.credibility_tier,
                source_url=candidate.url,
                retrieval_method="failed",
                downloaded_at_utc=timestamp,
                error_message=f"HTTP request failed: {exc}",
            )

        content_type = resp.headers.get("content-type", "")
        direct_ext = self._infer_extension(str(resp.url), content_type)

        # Case 1: Direct tabular file download
        if direct_ext is not None:
            filename = self._sanitize_filename(
                f"{candidate.candidate_id}_{candidate.domain}",
                ext=direct_ext,
            )
            save_path = self._resolve_non_colliding_path(filename)
            save_path.write_bytes(resp.content)
            rel_path = (
                str(save_path.relative_to(PROJECT_ROOT))
                if save_path.is_relative_to(PROJECT_ROOT)
                else str(save_path)
            )
            return RetrievalResult(
                success=True,
                candidate_id=candidate.candidate_id,
                provider=candidate.provider,
                credibility_tier=candidate.credibility_tier,
                source_url=candidate.url,
                retrieval_method="direct_file_download",
                saved_file_path=rel_path,
                downloaded_at_utc=timestamp,
            )

        # Case 2: HTML portal page -> extract largest statistical table
        if "text/html" in content_type.lower() or "<table" in resp.text.lower():
            try:
                tables = pd.read_html(io.StringIO(resp.text))
            except Exception as exc:
                return RetrievalResult(
                    success=False,
                    candidate_id=candidate.candidate_id,
                    provider=candidate.provider,
                    credibility_tier=candidate.credibility_tier,
                    source_url=candidate.url,
                    retrieval_method="failed",
                    downloaded_at_utc=timestamp,
                    error_message=f"No parseable HTML tables found: {exc}",
                )

            best_table = self._select_best_html_table(tables)
            if best_table is not None:
                filename = self._sanitize_filename(
                    f"{candidate.candidate_id}_{candidate.domain}_table",
                    ext=".csv",
                )
                save_path = self._resolve_non_colliding_path(filename)
                best_table.to_csv(save_path, index=False)
                rel_path = (
                    str(save_path.relative_to(PROJECT_ROOT))
                    if save_path.is_relative_to(PROJECT_ROOT)
                    else str(save_path)
                )
                return RetrievalResult(
                    success=True,
                    candidate_id=candidate.candidate_id,
                    provider=candidate.provider,
                    credibility_tier=candidate.credibility_tier,
                    source_url=candidate.url,
                    retrieval_method="html_table_extraction",
                    saved_file_path=rel_path,
                    downloaded_at_utc=timestamp,
                    rows_extracted=int(best_table.shape[0]),
                    columns_extracted=int(best_table.shape[1]),
                )

        return RetrievalResult(
            success=False,
            candidate_id=candidate.candidate_id,
            provider=candidate.provider,
            credibility_tier=candidate.credibility_tier,
            source_url=candidate.url,
            retrieval_method="failed",
            downloaded_at_utc=timestamp,
            error_message=f"URL returned unsupported content type '{content_type}' with no extractable data tables.",
        )

    def retrieve_best_candidate(
        self,
        candidates: list[DatasetCandidate],
        max_attempts: int = 6,
    ) -> RetrievalResult | None:
        """Iterate through ranked candidates until a tabular dataset is retrieved."""
        last_failure: RetrievalResult | None = None
        for candidate in candidates[:max_attempts]:
            result = self.retrieve_candidate(candidate)
            if result.success:
                return result
            last_failure = result
        return last_failure
    
    def download(
        self,
        candidates: list[DatasetCandidate] | DatasetCandidate,
        max_attempts: int = 6,
    ) -> RetrievalResult | None:
        """Unified download entrypoint supporting either a candidate list or single candidate."""
        if isinstance(candidates, DatasetCandidate):
            return self.retrieve_candidate(candidates)
        return self.retrieve_best_candidate(candidates, max_attempts=max_attempts)