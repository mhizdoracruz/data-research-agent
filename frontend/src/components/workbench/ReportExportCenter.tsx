'use client';

import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  Archive,
  CheckCircle2,
  Download,
  FileCode,
  FileSpreadsheet,
  FileJson,
  FileText,
  Loader2,
  PackageCheck,
  ShieldCheck,
} from 'lucide-react';
import {
  exportResearchReport,
  ResearchApiError,
  triggerBrowserArtifactDownload,
} from '@/lib/session-api';
import type {
  ApiExportedArtifactRecord,
  ApiReportExportResponse,
  DatasetSession,
  DescriptiveAnalysisResult,
  ExportFormat,
  StatisticalExecutionResponse,
} from '@/types/research';

interface ReportExportCenterProps {
  session: DatasetSession;
  descriptiveResult: DescriptiveAnalysisResult | null;
  inferentialResult: StatisticalExecutionResponse | null;
}

const FORMAT_META: Record<
  ExportFormat,
  { label: string; ext: string; description: string; icon: React.ComponentType<{ className?: string }> }
> = {
  markdown: {
    label: 'Markdown Report',
    ext: '.md',
    description: 'Publication-ready plain-text report with statistical tables and lineage audit.',
    icon: FileText,
  },
  html: {
    label: 'Standalone Offline HTML',
    ext: '.html',
    description: 'Self-contained HTML document with embedded figures and provenance header.',
    icon: FileCode,
  },
  docx: {
    label: 'Microsoft Word Report',
    ext: '.docx',
    description: 'Editable Word document with formatted schema, descriptive, and statistical tables.',
    icon: FileSpreadsheet,
  },
  json: {
    label: 'Provenance JSON Manifest',
    ext: '.json',
    description: 'Machine-verifiable schema, SHA-256 checksums, and structured findings.',
    icon: FileJson,
  },
  zip: {
    label: 'Reproducibility Bundle',
    ext: '.zip',
    description: 'Complete archive bundling all selected formats and active dataset snapshot.',
    icon: Archive,
  },
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function ReportExportCenter({
  session,
  descriptiveResult,
  inferentialResult,
}: ReportExportCenterProps) {
  const activeVersion =
    session.version_history.find((v) => v.version_id === session.current_version_id) ??
    session.version_history[session.version_history.length - 1] ??
    null;

  const isB3Aligned =
    descriptiveResult !== null &&
    (session.current_version_id === null ||
      descriptiveResult.provenance.dataset_version_id === session.current_version_id);

  const isB4Aligned =
    inferentialResult !== null &&
    (session.current_version_id === null ||
      inferentialResult.provenance.dataset_version_id === session.current_version_id);

  const [reportTitle, setReportTitle] = useState(
    `${session.dataset_title} — Empirical Research Report`
  );
  const [authorName, setAuthorName] = useState('');
  const [researchQuestion, setResearchQuestion] = useState('');
  const [executiveNotes, setExecutiveNotes] = useState('');

  const [selectedFormats, setSelectedFormats] = useState<ExportFormat[]>([
    'markdown',
    'html',
    'docx',
    'json',
    'zip',
  ]);
  const [includeSnapshotInZip, setIncludeSnapshotInZip] = useState(true);
  const [includeB3, setIncludeB3] = useState(isB3Aligned);
  const [includeB4, setIncludeB4] = useState(isB4Aligned);

  const [isExporting, setIsExporting] = useState(false);
  const [exportResponse, setExportResponse] = useState<ApiReportExportResponse | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [verifiedDownloads, setVerifiedDownloads] = useState<Record<string, string>>({});
  const [errorBanner, setErrorBanner] = useState<{
    code: string;
    message: string;
    isConflict?: boolean;
  } | null>(null);

  useEffect(() => {
    setReportTitle(`${session.dataset_title} — Empirical Research Report`);
    setExportResponse(null);
    setVerifiedDownloads({});
  }, [session.session_id, session.dataset_title]);

  useEffect(() => {
    setIncludeB3(isB3Aligned);
  }, [isB3Aligned]);

  useEffect(() => {
    setIncludeB4(isB4Aligned);
  }, [isB4Aligned]);

  const toggleFormat = (fmt: ExportFormat) => {
    setSelectedFormats((prev) =>
      prev.includes(fmt) ? prev.filter((f) => f !== fmt) : [...prev, fmt]
    );
  };

  const handleGenerateExport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (selectedFormats.length === 0 || isExporting) return;

    setIsExporting(true);
    setErrorBanner(null);
    setVerifiedDownloads({});

    try {
      const res = await exportResearchReport(session.session_id, {
        report_title: reportTitle.trim() || `${session.dataset_title} — Empirical Research Report`,
        author_name: authorName.trim() || undefined,
        research_question: researchQuestion.trim() || undefined,
        executive_notes: executiveNotes.trim() || undefined,
        formats: selectedFormats,
        include_dataset_snapshot_in_zip:
          selectedFormats.includes('zip') && includeSnapshotInZip,
        descriptive_results: includeB3 && descriptiveResult ? descriptiveResult : null,
        inferential_results: includeB4 && inferentialResult ? inferentialResult : null,
      });
      setExportResponse(res);
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({
          code: err.code,
          message: err.message,
          isConflict: err.isIntegrityConflict,
        });
      } else {
        setErrorBanner({
          code: 'EXPORT_FAILED',
          message:
            err instanceof Error
              ? err.message
              : 'Failed to generate reproducible report bundle.',
        });
      }
    } finally {
      setIsExporting(false);
    }
  };

  const handleDownloadArtifact = async (artifact: ApiExportedArtifactRecord) => {
    if (downloadingId) return;
    setDownloadingId(artifact.artifact_id);
    setErrorBanner(null);
    try {
      const downloaded = await triggerBrowserArtifactDownload(
        session.session_id,
        artifact.artifact_id,
        artifact.filename
      );
      setVerifiedDownloads((prev) => ({
        ...prev,
        [artifact.artifact_id]: downloaded.sha256Checksum ?? artifact.sha256_checksum,
      }));
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({
          code: err.code,
          message: err.message,
          isConflict: err.isIntegrityConflict,
        });
      } else {
        setErrorBanner({
          code: 'DOWNLOAD_FAILED',
          message:
            err instanceof Error ? err.message : 'Artifact download failed.',
        });
      }
    } finally {
      setDownloadingId(null);
    }
  };

  return (
    <div className="space-y-6">
      {/* Pre-Export Provenance & Lineage Readiness Check */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3.5">
          <div className="flex items-center gap-2">
            <PackageCheck className="h-4 w-4 text-indigo-600" />
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Research Reports
              </h3>
              <p className="text-xs text-slate-500">
                Verifies dataset SHA-256 integrity and binds descriptive and statistical findings into reproducible report artifacts.
              </p>
            </div>
          </div>

          {activeVersion && (
            <span
              className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 font-mono text-xs font-medium text-emerald-700 ring-1 ring-emerald-200"
              title={`Active SHA-256: ${activeVersion.sha256_checksum}`}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              {activeVersion.version_id} • {activeVersion.sha256_checksum.slice(0, 12)}…
            </span>
          )}
        </div>

        {/* Provenance Attachment Status Cards */}
        <div className="grid gap-3 sm:grid-cols-2">
          <div
            className={`rounded-xl border p-3.5 text-xs ${
              descriptiveResult === null
                ? 'border-slate-200 bg-slate-50/60'
                : isB3Aligned
                ? 'border-emerald-200 bg-emerald-50/40'
                : 'border-amber-200 bg-amber-50/60'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-slate-900">
                Descriptive Analysis
              </span>
              {descriptiveResult ? (
                <label className="flex cursor-pointer items-center gap-1.5 font-medium text-slate-800">
                  <input
                    type="checkbox"
                    checked={includeB3}
                    disabled={!isB3Aligned}
                    onChange={(e) => setIncludeB3(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                  />
                  Include
                </label>
              ) : (
                <span className="rounded bg-slate-200/70 px-2 py-0.5 text-[10px] font-medium text-slate-600">
                  Not Run
                </span>
              )}
            </div>
            <p className="mt-1 text-[11px] text-slate-600">
              {descriptiveResult === null
                ? 'Run Descriptive Analysis if you want summary statistics and charts included.'
                : isB3Aligned
                ? `Verified on ${descriptiveResult.provenance.dataset_version_id} (${descriptiveResult.analyzed_columns.length} vars, ${descriptiveResult.charts.length} charts).`
                : `Stale version (${descriptiveResult.provenance.dataset_version_id} ≠ ${session.current_version_id}). Re-run Descriptive Analysis to include.`}
            </p>
          </div>

          <div
            className={`rounded-xl border p-3.5 text-xs ${
              inferentialResult === null
                ? 'border-slate-200 bg-slate-50/60'
                : isB4Aligned
                ? 'border-emerald-200 bg-emerald-50/40'
                : 'border-amber-200 bg-amber-50/60'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-slate-900">
                Statistical Analysis
              </span>
              {inferentialResult ? (
                <label className="flex cursor-pointer items-center gap-1.5 font-medium text-slate-800">
                  <input
                    type="checkbox"
                    checked={includeB4}
                    disabled={!isB4Aligned}
                    onChange={(e) => setIncludeB4(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                  />
                  Include
                </label>
              ) : (
                <span className="rounded bg-slate-200/70 px-2 py-0.5 text-[10px] font-medium text-slate-600">
                  Not Run
                </span>
              )}
            </div>
            <p className="mt-1 text-[11px] text-slate-600">
              {inferentialResult === null
                ? 'Run Statistical Analysis if you want hypothesis tests or regression models included.'
                : isB4Aligned
                ? `Verified on ${inferentialResult.provenance.dataset_version_id} (${inferentialResult.results.length} model${inferentialResult.results.length === 1 ? '' : 's'}, α=${inferentialResult.alpha}).`
                : `Stale version (${inferentialResult.provenance.dataset_version_id} ≠ ${session.current_version_id}). Re-run Statistical Analysis to include.`}
            </p>
          </div>
        </div>

        {/* Report Metadata & Output Format Form */}
        <form onSubmit={handleGenerateExport} className="space-y-4 pt-2">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-medium text-slate-700">
                Report Title
              </label>
              <input
                type="text"
                required
                value={reportTitle}
                onChange={(e) => setReportTitle(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700">
                Author / Researcher Name (Optional)
              </label>
              <input
                type="text"
                value={authorName}
                onChange={(e) => setAuthorName(e.target.value)}
                placeholder="e.g., Dominic Chiyenkem Dorathy"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700">
              Research Question / Objective Statement (Optional)
            </label>
            <input
              type="text"
              value={researchQuestion}
              onChange={(e) => setResearchQuestion(e.target.value)}
              placeholder="Primary empirical question addressed in this study..."
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700">
              Executive Notes & Methodological Caveats (Optional)
            </label>
            <textarea
              rows={3}
              value={executiveNotes}
              onChange={(e) => setExecutiveNotes(e.target.value)}
              placeholder="Document key observations, scope boundaries, or domain caveats..."
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          {/* Export Formats */}
          <div className="space-y-2">
            <label className="block text-xs font-medium text-slate-700">
              Artifact Formats to Generate
            </label>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              {(['markdown', 'html', 'docx', 'json', 'zip'] as ExportFormat[]).map((fmt) => {
                const meta = FORMAT_META[fmt];
                const Icon = meta.icon;
                const checked = selectedFormats.includes(fmt);
                return (
                  <div
                    key={fmt}
                    onClick={() => toggleFormat(fmt)}
                    className={`cursor-pointer rounded-xl border p-3 transition ${
                      checked
                        ? 'border-indigo-400 bg-indigo-50/30 shadow-2xs'
                        : 'border-slate-200 bg-slate-50/40 hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <Icon
                        className={`h-4 w-4 ${
                          checked ? 'text-indigo-600' : 'text-slate-400'
                        }`}
                      />
                      <span className="rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-700">
                        {meta.ext}
                      </span>
                    </div>
                    <p className="mt-2 text-xs font-semibold text-slate-900">
                      {meta.label}
                    </p>
                    <p className="mt-0.5 text-[11px] leading-snug text-slate-500">
                      {meta.description}
                    </p>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
            <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={includeSnapshotInZip}
                disabled={!selectedFormats.includes('zip')}
                onChange={(e) => setIncludeSnapshotInZip(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-indigo-600 disabled:opacity-40"
              />
              Embed active CSV dataset snapshot inside ZIP bundle
            </label>

            <button
              type="submit"
              disabled={selectedFormats.length === 0 || isExporting}
              className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-5 py-2.5 text-xs font-semibold text-white shadow-xs transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-45"
            >
              {isExporting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Verifying Provenance & Building Artifacts...
                </>
              ) : (
                <>
                  <PackageCheck className="h-4 w-4" />
                  Generate Verified Export Bundle
                </>
              )}
            </button>
          </div>
        </form>
      </section>

      {errorBanner && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
          <div>
            <span className="font-semibold">
              [{errorBanner.code}
              {errorBanner.isConflict ? ' — Integrity Conflict' : ''}]
            </span>{' '}
            {errorBanner.message}
          </div>
        </div>
      )}

      {/* Generated Artifacts & Verified Download Cards */}
      {exportResponse && (
        <section className="space-y-4 rounded-2xl border border-emerald-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3.5">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-5 w-5 text-emerald-600" />
              <div>
                <h4 className="text-sm font-semibold text-slate-900">
                  Export Package Ready — {exportResponse.export_id}
                </h4>
                <p className="font-mono text-[11px] text-slate-500">
                  Version {exportResponse.provenance.active_version_id} •{' '}
                  {exportResponse.provenance.lineage_versions_verified} lineage version(s) verified • Active SHA-256:{' '}
                  {exportResponse.provenance.active_table_sha256.slice(0, 16)}…
                </p>
              </div>
            </div>

            <span className="rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700 ring-1 ring-emerald-200">
              SHA-256 Provenance Locked
            </span>
          </div>

          {exportResponse.warnings.length > 0 && (
            <div className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-xs text-amber-900">
              <div className="flex items-center gap-1.5 font-semibold">
                <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
                Exporter Notes:
              </div>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {exportResponse.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="grid gap-3 md:grid-cols-2">
            {exportResponse.artifacts.map((artifact) => {
              const meta = FORMAT_META[artifact.format];
              const Icon = meta.icon;
              const isDownloadingThis = downloadingId === artifact.artifact_id;
              const verifiedHash = verifiedDownloads[artifact.artifact_id];

              return (
                <div
                  key={artifact.artifact_id}
                  className="flex flex-col justify-between rounded-xl border border-slate-200 bg-slate-50/50 p-4"
                >
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <Icon className="h-4 w-4 shrink-0 text-indigo-600" />
                        <span
                          className="truncate font-mono text-xs font-semibold text-slate-900"
                          title={artifact.filename}
                        >
                          {artifact.filename}
                        </span>
                      </div>
                      <span className="shrink-0 rounded bg-slate-200/80 px-2 py-0.5 font-mono text-[10px] text-slate-700">
                        {formatBytes(artifact.size_bytes)}
                      </span>
                    </div>

                    <p
                      className="mt-2 truncate font-mono text-[11px] text-slate-500"
                      title={`SHA-256: ${artifact.sha256_checksum}`}
                    >
                      SHA-256: {artifact.sha256_checksum}
                    </p>
                  </div>

                  <div className="mt-3 flex items-center justify-between gap-2 border-t border-slate-200/80 pt-3">
                    {verifiedHash ? (
                      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-700">
                        <ShieldCheck className="h-3.5 w-3.5" />
                        Stream Verified
                      </span>
                    ) : (
                      <span className="text-[11px] text-slate-400">
                        Opaque token: {artifact.artifact_id.slice(0, 12)}…
                      </span>
                    )}

                    <button
                      type="button"
                      disabled={Boolean(downloadingId)}
                      onClick={() => handleDownloadArtifact(artifact)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                    >
                      {isDownloadingThis ? (
                        <>
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          Streaming...
                        </>
                      ) : (
                        <>
                          <Download className="h-3.5 w-3.5" />
                          Download
                        </>
                      )}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
