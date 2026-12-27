'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  CheckSquare,
  Compass,
  Loader2,
  Play,
  ShieldCheck,
  Sparkles,
  Square,
} from 'lucide-react';
import { PlotlyChartCard } from '@/components/workbench/PlotlyChartCard';
import {
  executeInferentialMethods,
  getInferentialRecommendations,
  ResearchApiError,
} from '@/lib/session-api';
import type {
  DatasetSession,
  MethodExecutionSpec,
  MethodRecommendation,
  MethodRecommendationResponse,
  MethodSuitability,
  StatisticalExecutionResponse,
  StatisticalMethodId,
} from '@/types/research';

interface InferentialPanelProps {
  session: DatasetSession;
  result: StatisticalExecutionResponse | null;
  onResultGenerated: (result: StatisticalExecutionResponse) => void;
}

const SUITABILITY_STYLES: Record<MethodSuitability, string> = {
  recommended: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  applicable: 'bg-sky-50 text-sky-700 ring-sky-200',
  caution: 'bg-amber-50 text-amber-800 ring-amber-200',
};

export function InferentialPanel({
  session,
  result,
  onResultGenerated,
}: InferentialPanelProps) {
  const [researchQuestion, setResearchQuestion] = useState('');
  const [recResponse, setRecResponse] = useState<MethodRecommendationResponse | null>(
    null
  );
  const [isLoadingRecs, setIsLoadingRecs] = useState(true);

  const [selectedIds, setSelectedIds] = useState<StatisticalMethodId[]>([]);
  const [paramDrafts, setParamDrafts] = useState<Record<string, string>>({});
  const [alpha, setAlpha] = useState<number>(0.05);

  const [isExecuting, setIsExecuting] = useState(false);
  const [errorBanner, setErrorBanner] = useState<{ code: string; message: string } | null>(
    null
  );

  const loadRecommendations = useCallback(
    async (question: string, signal?: AbortSignal) => {
      setIsLoadingRecs(true);
      setErrorBanner(null);
      try {
        const res = await getInferentialRecommendations(
          session.session_id,
          question,
          signal
        );
        setRecResponse(res);
        setSelectedIds([]);
        const initialDrafts: Record<string, string> = {};
        for (const item of res.recommendations) {
          initialDrafts[item.method_id] = JSON.stringify(
            item.suggested_parameters,
            null,
            2
          );
        }
        setParamDrafts(initialDrafts);
      } catch (err: unknown) {
        if ((err as Error)?.name === 'AbortError') return;
        setErrorBanner(
          err instanceof ResearchApiError
            ? { code: err.code, message: err.message }
            : {
                code: 'METHOD_REC_FAILED',
                message:
                  err instanceof Error
                    ? err.message
                    : 'Failed to load statistical method recommendations.',
              }
        );
      } finally {
        if (!signal?.aborted) {
          setIsLoadingRecs(false);
        }
      }
    },
    [session.session_id]
  );

  useEffect(() => {
    const controller = new AbortController();
    loadRecommendations('', controller.signal);
    return () => controller.abort();
  }, [loadRecommendations, session.current_version_id]);

  const toggleMethod = (methodId: StatisticalMethodId) => {
    setSelectedIds((prev) =>
      prev.includes(methodId)
        ? prev.filter((id) => id !== methodId)
        : [...prev, methodId]
    );
  };

  const handleExecuteSelected = async () => {
    if (selectedIds.length === 0 || isExecuting) return;
    setErrorBanner(null);

    const specs: MethodExecutionSpec[] = [];
    for (const methodId of selectedIds) {
      const raw = paramDrafts[methodId] ?? '{}';
      try {
        const parsed = JSON.parse(raw) as unknown;
        if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
          setErrorBanner({
            code: 'INVALID_METHOD_PARAMETERS',
            message: `Parameters for "${methodId}" must be a valid JSON object.`,
          });
          return;
        }
        specs.push({
          method_id: methodId,
          parameters: parsed as Record<string, unknown>,
        });
      } catch {
        setErrorBanner({
          code: 'INVALID_JSON',
          message: `Malformed JSON parameters in "${methodId}". Fix syntax before running.`,
        });
        return;
      }
    }

    setIsExecuting(true);
    try {
      const execRes = await executeInferentialMethods(session.session_id, {
        selected_methods: specs,
        alpha,
      });
      onResultGenerated(execRes);
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({ code: err.code, message: err.message });
      } else {
        setErrorBanner({
          code: 'INFERENTIAL_FAILED',
          message:
            err instanceof Error
              ? err.message
              : 'Inferential model execution failed.',
        });
      }
    } finally {
      setIsExecuting(false);
    }
  };

  const isStaleVersion =
    result !== null &&
    session.current_version_id !== null &&
    result.provenance.dataset_version_id !== session.current_version_id;

  return (
    <div className="space-y-6">
      {/* Research Question & Method Recommendation Form */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex items-center gap-2 border-b border-slate-100 pb-3.5">
          <Sparkles className="h-4 w-4 text-indigo-600" />
          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              Statistical Analysis
            </h3>
            <p className="text-xs text-slate-500">
              Align statistical tests with your research objective. Only methods you explicitly check and configure are executed.
            </p>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            loadRecommendations(researchQuestion);
          }}
          className="flex flex-wrap items-end gap-3"
        >
          <div className="min-w-[260px] flex-1">
            <label className="block text-xs font-medium text-slate-700">
              Research Question or Hypothesis (Optional)
            </label>
            <input
              type="text"
              value={researchQuestion}
              onChange={(e) => setResearchQuestion(e.target.value)}
              placeholder="e.g., Does revenue differ significantly across regions, or trend upward over time?"
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <button
            type="submit"
            disabled={isLoadingRecs}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
          >
            {isLoadingRecs ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Compass className="h-3.5 w-3.5 text-indigo-600" />
            )}
            Tailor Recommendations
          </button>
        </form>

        {errorBanner && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            <div>
              <span className="font-semibold">[{errorBanner.code}]</span> {errorBanner.message}
            </div>
          </div>
        )}

        {isLoadingRecs ? (
          <div className="flex items-center justify-center gap-2 py-8 text-xs text-slate-500">
            <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
            Evaluating variable roles and parametric assumptions...
          </div>
        ) : recResponse && recResponse.recommendations.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-6 text-center text-xs text-slate-500">
            No statistical methods matched the current variable types. Ensure at least two numeric or categorical variables are selected in Explore.
          </div>
        ) : (
          <div className="space-y-3">
            {recResponse?.recommendations.map((rec: MethodRecommendation) => {
              const isSelected = selectedIds.includes(rec.method_id);
              return (
                <div
                  key={rec.method_id}
                  className={`rounded-xl border p-4 transition ${
                    isSelected
                      ? 'border-indigo-300 bg-indigo-50/25 shadow-2xs'
                      : 'border-slate-200 bg-slate-50/40'
                  }`}
                >
                  <div
                    onClick={() => toggleMethod(rec.method_id)}
                    className="flex cursor-pointer flex-wrap items-start justify-between gap-2"
                  >
                    <div className="flex items-center gap-2.5">
                      {isSelected ? (
                        <CheckSquare className="h-4 w-4 shrink-0 text-indigo-600" />
                      ) : (
                        <Square className="h-4 w-4 shrink-0 text-slate-400" />
                      )}
                      <div>
                        <span className="text-xs font-semibold text-slate-900">
                          {rec.title}
                        </span>
                        <span className="ml-2 rounded bg-slate-200/80 px-2 py-0.5 text-[10px] font-medium text-slate-700">
                          {rec.category}
                        </span>
                      </div>
                    </div>

                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ring-1 ${
                        SUITABILITY_STYLES[rec.suitability]
                      }`}
                    >
                      {rec.suitability}
                    </span>
                  </div>

                  <p className="mt-2 text-xs text-slate-700">{rec.rationale}</p>

                  <div className="mt-2 grid gap-2 border-t border-slate-100 pt-2 text-[11px] text-slate-500 sm:grid-cols-2">
                    <div>
                      <span className="font-medium text-slate-600">Assumptions:</span>{' '}
                      {rec.assumptions.join('; ')}
                    </div>
                    <div>
                      <span className="font-medium text-slate-600">Limitations:</span>{' '}
                      {rec.limitations}
                    </div>
                  </div>

                  {isSelected && (
                    <div className="mt-3 space-y-1 border-t border-indigo-100 pt-3">
                      <label className="block text-[11px] font-medium text-slate-700">
                        Execution Parameters (JSON — editable before run)
                      </label>
                      <textarea
                        rows={4}
                        value={paramDrafts[rec.method_id] ?? '{}'}
                        onChange={(e) =>
                          setParamDrafts((prev) => ({
                            ...prev,
                            [rec.method_id]: e.target.value,
                          }))
                        }
                        className="w-full rounded-lg border border-slate-300 bg-white p-2.5 font-mono text-[11px] text-slate-900 focus:border-indigo-500 focus:outline-none"
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {/* Execution Controls */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
          <div className="flex items-center gap-3 text-xs">
            <label htmlFor="alpha-select" className="font-medium text-slate-700">
              Significance Level (α):
            </label>
            <select
              id="alpha-select"
              value={alpha}
              onChange={(e) => setAlpha(Number(e.target.value))}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-900"
            >
              <option value={0.01}>0.01 (99% CI)</option>
              <option value={0.05}>0.05 (95% CI)</option>
              <option value={0.1}>0.10 (90% CI)</option>
            </select>
          </div>

          <button
            type="button"
            disabled={selectedIds.length === 0 || isExecuting}
            onClick={handleExecuteSelected}
            className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-semibold text-white shadow-xs transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {isExecuting ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Running Inferential Models...
              </>
            ) : (
              <>
                <Play className="h-4 w-4" />
                Execute Selected Models ({selectedIds.length})
              </>
            )}
          </button>
        </div>
      </section>

      {isStaleVersion && (
        <div className="flex items-center gap-2.5 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
          <span>
            Displayed inferential findings belong to version{' '}
            <code className="font-mono">{result.provenance.dataset_version_id}</code>, whereas active version is{' '}
            <code className="font-mono">{session.current_version_id}</code>. Re-execute models before exporting.
          </span>
        </div>
      )}

      {/* Inferential Results */}
      {result && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-emerald-50/60 px-4 py-2.5 text-xs text-emerald-900">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-emerald-600" />
              <span>
                Verified Version{' '}
                <code className="font-mono font-semibold">
                  {result.provenance.dataset_version_id}
                </code>{' '}
                • α = {result.alpha} • {result.results.length} model
                {result.results.length === 1 ? '' : 's'} executed
              </span>
            </div>
            <span className="font-mono text-[11px] text-emerald-800">
              SHA-256: {result.provenance.dataset_sha256.slice(0, 16)}…
            </span>
          </div>

          {result.results.map((mr) => {
            const metricEntries = Object.entries(mr.summary_metrics ?? {});
            const tableColumns =
              mr.result_table.length > 0 ? Object.keys(mr.result_table[0]) : [];

            return (
              <section
                key={mr.method_id}
                className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
                  <div>
                    <h4 className="text-sm font-semibold text-slate-900">{mr.title}</h4>
                    <p className="mt-0.5 text-xs text-slate-500">
                      Sample size used: n = {mr.sample_size_used.toLocaleString()} • α ={' '}
                      {mr.alpha}
                    </p>
                  </div>
                  <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700 ring-1 ring-indigo-200">
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {mr.method_id}
                  </span>
                </div>

                {/* Headline Finding */}
                <div className="rounded-xl border border-indigo-100 bg-indigo-50/40 px-4 py-3 text-xs font-medium text-slate-900">
                  {mr.headline_finding}
                </div>

                {/* Assumption Warnings */}
                {mr.assumption_warnings.length > 0 && (
                  <div className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-xs text-amber-900">
                    <p className="font-semibold">Assumption Diagnostics:</p>
                    <ul className="mt-1 list-disc space-y-0.5 pl-4">
                      {mr.assumption_warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Summary Metrics */}
                {metricEntries.length > 0 && (
                  <div className="grid gap-2.5 sm:grid-cols-4">
                    {metricEntries.map(([key, val]) => (
                      <div key={key} className="rounded-xl bg-slate-50 p-3">
                        <p className="truncate font-mono text-[10px] uppercase text-slate-500">
                          {key}
                        </p>
                        <p className="mt-0.5 font-mono text-xs font-semibold text-slate-900">
                          {typeof val === 'number'
                            ? Number.isInteger(val)
                              ? val.toLocaleString()
                              : val.toFixed(4)
                            : String(val ?? '—')}
                        </p>
                      </div>
                    ))}
                  </div>
                )}

                {/* Detailed Parameter / Test Table */}
                {tableColumns.length > 0 && (
                  <div className="overflow-x-auto rounded-xl border border-slate-200">
                    <table className="min-w-full divide-y divide-slate-200 text-xs">
                      <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                        <tr>
                          {tableColumns.map((col) => (
                            <th key={col} className="whitespace-nowrap px-3 py-2 text-left">
                              {col}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {mr.result_table.map((row, rIdx) => (
                          <tr key={rIdx} className="hover:bg-slate-50/70">
                            {tableColumns.map((col) => {
                              const cell = row[col];
                              return (
                                <td
                                  key={col}
                                  className="whitespace-nowrap px-3 py-2 font-mono text-slate-700"
                                >
                                  {typeof cell === 'number'
                                    ? Number.isInteger(cell)
                                      ? cell.toLocaleString()
                                      : cell.toFixed(4)
                                    : String(cell ?? '—')}
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {/* Methodological Interpretation */}
                <p className="text-xs leading-relaxed text-slate-700">
                  <strong className="text-slate-900">Interpretation:</strong>{' '}
                  {mr.interpretation}
                </p>

                {/* Diagnostic Chart */}
                {mr.chart && <PlotlyChartCard spec={mr.chart} />}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}
