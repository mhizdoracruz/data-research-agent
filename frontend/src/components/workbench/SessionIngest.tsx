'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  CheckSquare,
  Database,
  ExternalLink,
  FileSpreadsheet,
  FolderOpen,
  Globe,
  Loader2,
  Search,
  Server,
  Square,
  UploadCloud,
} from 'lucide-react';
import {
  checkHealth,
  createSessionFromUpload,
  createSessionFromWarehouse,
  discoverWarehouses,
  getApiBaseUrl,
  getSession,
  ResearchApiError,
} from '@/lib/session-api';
import type {
  DatasetSession,
  DiscoveryResponse,
  HealthResponse,
  WarehouseDatasetOption,
} from '@/types/research';

interface SessionIngestProps {
  onSessionLoaded: (session: DatasetSession) => void;
}

type IngestMode = 'upload' | 'warehouse';

const ALLOWED_EXTENSIONS = ['.csv', '.xlsx', '.xls'];
const MAX_CLIENT_BYTES = 50 * 1024 * 1024;

const SAMPLE_QUERIES = [
  { label: 'GDP Growth & Inflation', topic: 'GDP growth rate and inflation', iso3: 'NGA' },
  { label: 'CO2 Emissions', topic: 'CO2 emissions per capita', iso3: '' },
  { label: 'Unemployment Rate', topic: 'Unemployment rate labor force', iso3: 'USA' },
  { label: 'Life Expectancy & Health', topic: 'Life expectancy at birth health expenditure', iso3: '' },
];

export function SessionIngest({ onSessionLoaded }: SessionIngestProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [ingestMode, setIngestMode] = useState<IngestMode>('upload');

  // Local Upload State
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [datasetTitle, setDatasetTitle] = useState('');
  const [sheetName, setSheetName] = useState('0');
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);

  // Warehouse Discovery State
  const [warehouseTopic, setWarehouseTopic] = useState('');
  const [countryIso3, setCountryIso3] = useState('');
  const [latitudeInput, setLatitudeInput] = useState('');
  const [longitudeInput, setLongitudeInput] = useState('');
  const [isSearchingWarehouse, setIsSearchingWarehouse] = useState(false);
  const [discoveryResult, setDiscoveryResult] = useState<DiscoveryResponse | null>(null);
  const [selectedCandidateIds, setSelectedCandidateIds] = useState<string[]>([]);
  const [warehouseCustomTitle, setWarehouseCustomTitle] = useState('');
  const [isImportingWarehouse, setIsImportingWarehouse] = useState(false);

  // Resume Session State
  const [resumeSessionId, setResumeSessionId] = useState('');
  const [isResuming, setIsResuming] = useState(false);

  const [errorBanner, setErrorBanner] = useState<{ code: string; message: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    checkHealth(controller.signal)
      .then((res) => {
        setHealth(res);
        setHealthError(null);
      })
      .catch((err: unknown) => {
        if ((err as Error)?.name === 'AbortError') return;
        setHealth(null);
        setHealthError(
          err instanceof Error ? err.message : 'Unable to reach FastAPI backend.'
        );
      });
    return () => controller.abort();
  }, []);

  const isExcelFile =
    selectedFile !== null &&
    (selectedFile.name.toLowerCase().endsWith('.xlsx') ||
      selectedFile.name.toLowerCase().endsWith('.xls'));

  const handleCandidateFile = useCallback((file: File | undefined) => {
    if (!file) return;
    setErrorBanner(null);

    const lower = file.name.toLowerCase();
    const hasValidExt = ALLOWED_EXTENSIONS.some((ext) => lower.endsWith(ext));
    if (!hasValidExt) {
      setSelectedFile(null);
      setErrorBanner({
        code: 'UNSUPPORTED_FILE_TYPE',
        message: 'Only .csv, .xlsx, and .xls files are supported.',
      });
      return;
    }

    if (file.size === 0) {
      setSelectedFile(null);
      setErrorBanner({
        code: 'EMPTY_UPLOAD',
        message: 'The selected file is empty (0 bytes).',
      });
      return;
    }

    if (file.size > MAX_CLIENT_BYTES) {
      setSelectedFile(null);
      setErrorBanner({
        code: 'UPLOAD_TOO_LARGE',
        message: 'File exceeds the 50 MB upload limit.',
      });
      return;
    }

    setSelectedFile(file);
    setDatasetTitle((prev) => {
      if (prev.trim().length > 0) return prev;
      return file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
    });
  }, []);

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile || isUploading) return;

    setIsUploading(true);
    setErrorBanner(null);
    try {
      const session = await createSessionFromUpload(selectedFile, {
        datasetTitle,
        sheetName: isExcelFile ? sheetName : undefined,
      });
      onSessionLoaded(session);
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({ code: err.code, message: err.message });
      } else {
        setErrorBanner({
          code: 'UPLOAD_FAILED',
          message: err instanceof Error ? err.message : 'Dataset upload failed.',
        });
      }
    } finally {
      setIsUploading(false);
    }
  };

  const executeWarehouseSearch = async (
    topicValue: string,
    iso3Value: string,
    latValue: string,
    lonValue: string
  ) => {
    const trimmedTopic = topicValue.trim();
    if (!trimmedTopic || isSearchingWarehouse) return;

    setIsSearchingWarehouse(true);
    setErrorBanner(null);
    setSelectedCandidateIds([]);

    const parsedLat = latValue.trim() !== '' ? Number(latValue) : null;
    const parsedLon = lonValue.trim() !== '' ? Number(lonValue) : null;

    if (
      (parsedLat !== null && !Number.isFinite(parsedLat)) ||
      (parsedLon !== null && !Number.isFinite(parsedLon))
    ) {
      setIsSearchingWarehouse(false);
      setErrorBanner({
        code: 'INVALID_COORDINATES',
        message: 'Latitude and longitude must be valid decimal numbers.',
      });
      return;
    }

    try {
      const res = await discoverWarehouses({
        topic: trimmedTopic,
        country_iso3: iso3Value.trim() ? iso3Value.trim().toUpperCase() : null,
        latitude: parsedLat,
        longitude: parsedLon,
      });
      setDiscoveryResult(res);
      if (res.ranked_candidates.length > 0) {
        setSelectedCandidateIds([res.ranked_candidates[0].candidate_id]);
      }
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({ code: err.code, message: err.message });
      } else {
        setErrorBanner({
          code: 'WAREHOUSE_SEARCH_FAILED',
          message:
            err instanceof Error
              ? err.message
              : 'Failed to query live data warehouses.',
        });
      }
    } finally {
      setIsSearchingWarehouse(false);
    }
  };

  const handleWarehouseSearchSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    await executeWarehouseSearch(
      warehouseTopic,
      countryIso3,
      latitudeInput,
      longitudeInput
    );
  };

  const toggleCandidateSelection = (candidateId: string) => {
    setSelectedCandidateIds((prev) =>
      prev.includes(candidateId)
        ? prev.filter((id) => id !== candidateId)
        : [...prev, candidateId]
    );
  };

  const handleImportWarehouseCandidates = async () => {
    if (!discoveryResult || selectedCandidateIds.length === 0 || isImportingWarehouse) {
      return;
    }

    const chosen: WarehouseDatasetOption[] = discoveryResult.ranked_candidates.filter((c) =>
      selectedCandidateIds.includes(c.candidate_id)
    );
    if (chosen.length === 0) return;

    setIsImportingWarehouse(true);
    setErrorBanner(null);

    try {
      const session = await createSessionFromWarehouse({
        selected_candidates: chosen,
        custom_title: warehouseCustomTitle.trim() || null,
      });
      onSessionLoaded(session);
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({ code: err.code, message: err.message });
      } else {
        setErrorBanner({
          code: 'WAREHOUSE_IMPORT_FAILED',
          message:
            err instanceof Error
              ? err.message
              : 'Failed to fetch and verify warehouse dataset.',
        });
      }
    } finally {
      setIsImportingWarehouse(false);
    }
  };

  const handleResumeSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = resumeSessionId.trim();
    if (!trimmed || isResuming) return;

    setIsResuming(true);
    setErrorBanner(null);
    try {
      const session = await getSession(trimmed);
      onSessionLoaded(session);
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({ code: err.code, message: err.message });
      } else {
        setErrorBanner({
          code: 'SESSION_LOAD_FAILED',
          message: err instanceof Error ? err.message : 'Could not load session.',
        });
      }
    } finally {
      setIsResuming(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {/* Backend Readiness Status Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
        <div className="flex items-center gap-2.5 text-sm">
          <Server className="h-4 w-4 text-slate-500" />
          <span className="font-medium text-slate-700">Research Engine API:</span>
          <code className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
            {getApiBaseUrl()}
          </code>
        </div>
        {health ? (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700 ring-1 ring-emerald-200">
            <CheckCircle2 className="h-3.5 w-3.5" />
            Research Engine Online
          </span>
        ) : (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800 ring-1 ring-amber-200">
            <AlertCircle className="h-3.5 w-3.5" />
            {healthError ? 'Backend Offline — Start uvicorn api.main:app' : 'Checking API...'}
          </span>
        )}
      </div>

      {errorBanner && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
          <div>
            <span className="font-semibold">[{errorBanner.code}]</span> {errorBanner.message}
          </div>
        </div>
      )}

      <div className="grid gap-6 md:grid-cols-5">
        {/* Primary Data Source Card (Local Upload OR Live Warehouse Discovery) */}
        <div className="space-y-5 rounded-2xl border border-slate-200 bg-white p-6 shadow-xs md:col-span-3">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                Start New Analysis
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Upload a local spreadsheet or search live institutional data warehouses.
              </p>
            </div>

            {/* Source Mode Switcher */}
            <div className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs">
              <button
                type="button"
                onClick={() => {
                  setIngestMode('upload');
                  setErrorBanner(null);
                }}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition ${
                  ingestMode === 'upload'
                    ? 'bg-white text-slate-900 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                <UploadCloud className="h-3.5 w-3.5" />
                Upload File
              </button>
              <button
                type="button"
                onClick={() => {
                  setIngestMode('warehouse');
                  setErrorBanner(null);
                }}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition ${
                  ingestMode === 'warehouse'
                    ? 'bg-white text-indigo-700 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                <Globe className="h-3.5 w-3.5" />
                Data Warehouses
              </button>
            </div>
          </div>

          {ingestMode === 'upload' ? (
            <form onSubmit={handleUploadSubmit} className="space-y-4">
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setIsDragging(false);
                  handleCandidateFile(e.dataTransfer.files?.[0]);
                }}
                onClick={() => fileInputRef.current?.click()}
                className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-8 text-center transition ${
                  isDragging
                    ? 'border-indigo-500 bg-indigo-50/60'
                    : selectedFile
                    ? 'border-emerald-400 bg-emerald-50/40'
                    : 'border-slate-300 bg-slate-50/60 hover:border-slate-400 hover:bg-slate-50'
                }`}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv,.xlsx,.xls"
                  className="hidden"
                  onChange={(e) => handleCandidateFile(e.target.files?.[0])}
                />
                {selectedFile ? (
                  <>
                    <FileSpreadsheet className="h-8 w-8 text-emerald-600" />
                    <p className="mt-2 text-sm font-medium text-slate-900">
                      {selectedFile.name}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {(selectedFile.size / 1024).toFixed(1)} KB — Click or drop to replace
                    </p>
                  </>
                ) : (
                  <>
                    <UploadCloud className="h-8 w-8 text-slate-400" />
                    <p className="mt-2 text-sm font-medium text-slate-700">
                      Drop CSV or Excel file here, or click to browse
                    </p>
                    <p className="mt-0.5 text-xs text-slate-500">Maximum size: 50 MB</p>
                  </>
                )}
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <div className={isExcelFile ? 'sm:col-span-2' : 'sm:col-span-3'}>
                  <label className="block text-xs font-medium text-slate-700">
                    Dataset Title (Optional)
                  </label>
                  <input
                    type="text"
                    value={datasetTitle}
                    onChange={(e) => setDatasetTitle(e.target.value)}
                    placeholder="e.g., Q4 Regional Sales Survey"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                  />
                </div>

                {isExcelFile && (
                  <div>
                    <label className="block text-xs font-medium text-slate-700">
                      Sheet Name / Index
                    </label>
                    <input
                      type="text"
                      value={sheetName}
                      onChange={(e) => setSheetName(e.target.value)}
                      placeholder="0"
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                )}
              </div>

              <button
                type="submit"
                disabled={!selectedFile || isUploading}
                className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {isUploading ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Ingesting & Profiling Dataset...
                  </>
                ) : (
                  <>
                    <UploadCloud className="h-4 w-4" />
                    Start Analysis
                  </>
                )}
              </button>
            </form>
          ) : (
            <form onSubmit={handleWarehouseSearchSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-700">
                  Research Topic or Economic / Climate Indicator
                </label>
                <input
                  type="text"
                  required
                  value={warehouseTopic}
                  onChange={(e) => setWarehouseTopic(e.target.value)}
                  placeholder="e.g., GDP growth rate, inflation, CO2 emissions, unemployment..."
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                />
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-slate-400">Quick search:</span>
                  {SAMPLE_QUERIES.map((sq) => (
                    <button
                      key={sq.label}
                      type="button"
                      onClick={() => {
                        setWarehouseTopic(sq.topic);
                        setCountryIso3(sq.iso3);
                        executeWarehouseSearch(sq.topic, sq.iso3, latitudeInput, longitudeInput);
                      }}
                      className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] text-slate-600 hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700"
                    >
                      {sq.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <div>
                  <label className="block text-xs font-medium text-slate-700">
                    Country ISO-3 (Opt.)
                  </label>
                  <input
                    type="text"
                    maxLength={3}
                    value={countryIso3}
                    onChange={(e) => setCountryIso3(e.target.value.toUpperCase())}
                    placeholder="e.g., NGA, USA"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs uppercase text-slate-900 placeholder:font-sans placeholder:normal-case placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-medium text-slate-700">
                    Latitude (Opt.)
                  </label>
                  <input
                    type="text"
                    value={latitudeInput}
                    onChange={(e) => setLatitudeInput(e.target.value)}
                    placeholder="e.g., 6.5244"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 placeholder:font-sans placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-medium text-slate-700">
                    Longitude (Opt.)
                  </label>
                  <input
                    type="text"
                    value={longitudeInput}
                    onChange={(e) => setLongitudeInput(e.target.value)}
                    placeholder="e.g., 3.3792"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 placeholder:font-sans placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={!warehouseTopic.trim() || isSearchingWarehouse}
                className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {isSearchingWarehouse ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Querying World Bank, IMF, OECD & Repositories...
                  </>
                ) : (
                  <>
                    <Search className="h-4 w-4" />
                    Search Data Warehouses
                  </>
                )}
              </button>
            </form>
          )}
        </div>

        {/* Resume Existing Session Card */}
        <form
          onSubmit={handleResumeSubmit}
          className="flex flex-col justify-between space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-xs md:col-span-2"
        >
          <div className="space-y-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                Continue Previous Analysis
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Reload a previously saved session with its complete version history intact.
              </p>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700">Session ID</label>
              <input
                type="text"
                value={resumeSessionId}
                onChange={(e) => setResumeSessionId(e.target.value)}
                placeholder="sess_20261127T..."
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={!resumeSessionId.trim() || isResuming}
            className="inline-flex w-full items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-medium text-slate-800 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isResuming ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Loading Session...
              </>
            ) : (
              <>
                <FolderOpen className="h-4 w-4" />
                Continue Analysis
              </>
            )}
          </button>
        </form>
      </div>

      {/* Live Warehouse Candidate Results Panel */}
      {ingestMode === 'warehouse' && discoveryResult && (
        <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <Database className="h-4 w-4 text-indigo-600" />
                <h3 className="text-sm font-semibold text-slate-900">
                  Verified Warehouse Datasets ({discoveryResult.ranked_candidates.length})
                </h3>
                {discoveryResult.geography.location_name && (
                  <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-medium text-indigo-700 ring-1 ring-indigo-200">
                    Scope: {discoveryResult.geography.location_name}
                    {discoveryResult.geography.iso3
                      ? ` (${discoveryResult.geography.iso3})`
                      : ''}
                  </span>
                )}
              </div>
              <p className="mt-1 text-xs text-slate-500">
                Select one dataset for direct exploration or check multiple datasets to merge them on shared keys.
              </p>
            </div>

            {/* Connector Status Badges */}
            <div className="flex flex-wrap items-center gap-1.5">
              {discoveryResult.provider_diagnostics.map((diag) => (
                <span
                  key={diag.provider_key}
                  title={
                    diag.error
                      ? diag.error.message
                      : `${diag.candidates_returned} dataset(s) returned in ${diag.duration_seconds.toFixed(1)}s`
                  }
                  className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ring-1 ${
                    diag.status === 'success'
                      ? 'bg-emerald-50 text-emerald-700 ring-emerald-200'
                      : diag.status === 'partial_or_warning'
                      ? 'bg-amber-50 text-amber-800 ring-amber-200'
                      : 'bg-slate-100 text-slate-600 ring-slate-200'
                  }`}
                >
                  {diag.warehouse_name}: {diag.candidates_returned}
                </span>
              ))}
            </div>
          </div>

          {discoveryResult.ranked_candidates.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-8 text-center text-xs text-slate-500">
              No matching tabular datasets were returned for this query. Try broadening your indicator keywords or specifying an ISO-3 country code.
            </div>
          ) : (
            <>
              <div className="space-y-3">
                {discoveryResult.ranked_candidates.map((cand) => {
                  const checked = selectedCandidateIds.includes(cand.candidate_id);
                  const yearSpan =
                    cand.coverage_start_year && cand.coverage_end_year
                      ? `${cand.coverage_start_year}–${cand.coverage_end_year}`
                      : cand.coverage_start_year
                      ? `From ${cand.coverage_start_year}`
                      : null;

                  return (
                    <div
                      key={cand.candidate_id}
                      onClick={() => toggleCandidateSelection(cand.candidate_id)}
                      className={`cursor-pointer rounded-xl border p-4 transition ${
                        checked
                          ? 'border-indigo-400 bg-indigo-50/25 shadow-2xs'
                          : 'border-slate-200 bg-slate-50/40 hover:border-slate-300'
                      }`}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex items-start gap-2.5">
                          {checked ? (
                            <CheckSquare className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
                          ) : (
                            <Square className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                          )}
                          <div>
                            <h4 className="text-xs font-semibold text-slate-900 sm:text-sm">
                              {cand.title}
                            </h4>
                            <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                              <span className="font-medium text-slate-700">
                                {cand.warehouse_name}
                              </span>
                              <span>•</span>
                              <span>{cand.publisher}</span>
                              {yearSpan && (
                                <>
                                  <span>•</span>
                                  <span className="font-mono">{yearSpan}</span>
                                </>
                              )}
                              {cand.verified_observation_count !== null && (
                                <>
                                  <span>•</span>
                                  <span>
                                    {cand.verified_observation_count.toLocaleString()} obs
                                  </span>
                                </>
                              )}
                            </div>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                          {cand.ranking && (
                            <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 font-mono font-medium text-emerald-700 ring-1 ring-emerald-200">
                              Match {cand.ranking.total_score.toFixed(0)}%
                            </span>
                          )}
                          <span className="rounded bg-slate-200/80 px-2 py-0.5 font-mono text-[10px] uppercase text-slate-700">
                            {cand.detected_format}
                          </span>
                          <a
                            href={cand.source_url}
                            target="_blank"
                            rel="noreferrer"
                            onClick={(e) => e.stopPropagation()}
                            className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-slate-600 hover:text-indigo-600"
                            title="Open official dataset source"
                          >
                            Source
                            <ExternalLink className="h-2.5 w-2.5" />
                          </a>
                        </div>
                      </div>

                      {cand.description && (
                        <p className="mt-2 line-clamp-2 text-xs text-slate-600">
                          {cand.description}
                        </p>
                      )}

                      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2 text-[11px] text-slate-500">
                        <div className="flex flex-wrap items-center gap-1">
                          <span className="font-medium text-slate-600">Variables:</span>
                          {cand.variables_preview.slice(0, 6).map((v) => (
                            <span
                              key={v}
                              className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-700"
                            >
                              {v}
                            </span>
                          ))}
                        </div>
                        <span>License: {cand.license_info}</span>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Import Action Bar */}
              <div className="flex flex-wrap items-end justify-between gap-3 border-t border-slate-100 pt-4">
                <div className="min-w-[240px] flex-1">
                  <label className="block text-xs font-medium text-slate-700">
                    Workspace Dataset Title (Optional)
                  </label>
                  <input
                    type="text"
                    value={warehouseCustomTitle}
                    onChange={(e) => setWarehouseCustomTitle(e.target.value)}
                    placeholder="Auto-generated from selected warehouse dataset(s)"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                  />
                </div>

                <button
                  type="button"
                  disabled={selectedCandidateIds.length === 0 || isImportingWarehouse}
                  onClick={handleImportWarehouseCandidates}
                  className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-5 py-2.5 text-xs font-semibold text-white shadow-xs transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {isImportingWarehouse ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      Fetching, Verifying & Profiling...
                    </>
                  ) : (
                    <>
                      <Database className="h-4 w-4" />
                      {selectedCandidateIds.length > 1
                        ? `Merge & Import ${selectedCandidateIds.length} Datasets`
                        : 'Import Dataset & Start Analysis'}
                    </>
                  )}
                </button>
              </div>
            </>
          )}
        </section>
      )}
    </div>
  );
}
