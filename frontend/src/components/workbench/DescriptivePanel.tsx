'use client';

import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  BarChart3,
  Grid,
  Loader2,
  Play,
  ShieldCheck,
  Table2,
} from 'lucide-react';
import { PlotlyChartCard } from '@/components/workbench/PlotlyChartCard';
import { ResearchApiError, runDescriptiveAnalysis } from '@/lib/session-api';
import type {
  CorrelationMatrixSpec,
  CrossTabRequest,
  DatasetSession,
  DescriptiveAnalysisResult,
} from '@/types/research';

interface DescriptivePanelProps {
  session: DatasetSession;
  result: DescriptiveAnalysisResult | null;
  onResultGenerated: (result: DescriptiveAnalysisResult) => void;
}

function fmt(val: number | null | undefined, digits = 3): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return Math.abs(val) >= 10000
    ? val.toLocaleString(undefined, { maximumFractionDigits: 2 })
    : val.toFixed(digits);
}

function CorrelationHeatmapTable({ spec }: { spec: CorrelationMatrixSpec }) {
  return (
    <div className="space-y-2 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex items-center justify-between">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-700">
          {spec.method === 'pearson' ? 'Pearson (r)' : 'Spearman Rank (ρ)'} Correlation Matrix
        </h4>
        <span className="text-[11px] text-slate-500">
          {spec.variables.length} numeric variables
        </span>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200">
        <table className="min-w-full divide-y divide-slate-200 text-xs">
          <thead className="bg-slate-50">
            <tr>
              <th className="px-3 py-2 text-left font-semibold text-slate-700">Variable</th>
              {spec.variables.map((v) => (
                <th
                  key={v}
                  className="whitespace-nowrap px-3 py-2 text-right font-mono font-semibold text-slate-700"
                >
                  {v}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {spec.variables.map((rowVar, rIdx) => (
              <tr key={rowVar}>
                <td className="whitespace-nowrap px-3 py-2 font-mono font-medium text-slate-900">
                  {rowVar}
                </td>
                {spec.variables.map((colVar, cIdx) => {
                  const val = spec.matrix[rIdx]?.[cIdx] ?? null;
                  const pairN = spec.pairwise_n_matrix[rIdx]?.[cIdx] ?? 0;
                  const abs = val !== null ? Math.abs(val) : 0;
                  let cellTone = 'text-slate-700';
                  if (val !== null && rIdx !== cIdx) {
                    if (abs >= 0.7) {
                      cellTone =
                        val > 0
                          ? 'bg-indigo-100/80 font-semibold text-indigo-900'
                          : 'bg-rose-100/80 font-semibold text-rose-900';
                    } else if (abs >= 0.4) {
                      cellTone =
                        val > 0
                          ? 'bg-indigo-50/70 font-medium text-indigo-800'
                          : 'bg-rose-50/70 font-medium text-rose-800';
                    }
                  }

                  return (
                    <td
                      key={`${rowVar}-${colVar}`}
                      className={`whitespace-nowrap px-3 py-2 text-right font-mono ${cellTone}`}
                      title={`Pairwise n = ${pairN}`}
                    >
                      {val === null ? '—' : val.toFixed(3)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function DescriptivePanel({
  session,
  result,
  onResultGenerated,
}: DescriptivePanelProps) {
  const allColumns = session.variable_profiles.map((v) => v.name);
  const categoricalColumns = session.variable_profiles
    .filter(
      (v) => v.semantic_role === 'categorical' || v.semantic_role === 'boolean'
    )
    .map((v) => v.name);
  const numericColumns = session.variable_profiles
    .filter(
      (v) =>
        v.semantic_role === 'numeric_continuous' ||
        v.semantic_role === 'numeric_discrete'
    )
    .map((v) => v.name);

  const [topNCategories, setTopNCategories] = useState(10);
  const [includeCharts, setIncludeCharts] = useState(true);

  const [enableCrosstab, setEnableCrosstab] = useState(false);
  const [ctRowVar, setCtRowVar] = useState(
    categoricalColumns[0] ?? allColumns[0] ?? ''
  );
  const [ctColVar, setCtColVar] = useState(
    categoricalColumns[1] ?? categoricalColumns[0] ?? allColumns[1] ?? allColumns[0] ?? ''
  );
  const [ctValueVar, setCtValueVar] = useState('');
  const [ctAggFunc, setCtAggFunc] = useState<'count' | 'mean' | 'sum' | 'median'>('count');
  const [ctNormalize, setCtNormalize] = useState<'none' | 'index' | 'columns' | 'all'>('none');

  const [isRunning, setIsRunning] = useState(false);
  const [errorBanner, setErrorBanner] = useState<{ code: string; message: string } | null>(
    null
  );

  useEffect(() => {
    setCtRowVar(categoricalColumns[0] ?? allColumns[0] ?? '');
    setCtColVar(
      categoricalColumns[1] ?? categoricalColumns[0] ?? allColumns[1] ?? allColumns[0] ?? ''
    );
  }, [session.session_id]);

  const handleRunDescriptive = async () => {
    if (isRunning) return;
    setIsRunning(true);
    setErrorBanner(null);

    const crosstab: CrossTabRequest | null =
      enableCrosstab && ctRowVar && ctColVar
        ? {
            row_variable: ctRowVar,
            col_variable: ctColVar,
            value_variable: ctValueVar.trim().length > 0 ? ctValueVar : null,
            agg_func: ctValueVar.trim().length > 0 ? ctAggFunc : 'count',
            normalize: ctNormalize,
          }
        : null;

    try {
      const res = await runDescriptiveAnalysis(session.session_id, {
        selected_variables: session.active_selection.selected_columns,
        crosstab,
        top_n_categories: topNCategories,
        include_charts: includeCharts,
        max_plot_points: 2000,
      });
      onResultGenerated(res);
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({ code: err.code, message: err.message });
      } else {
        setErrorBanner({
          code: 'DESCRIPTIVE_FAILED',
          message:
            err instanceof Error
              ? err.message
              : 'Failed to execute descriptive statistical analysis.',
        });
      }
    } finally {
      setIsRunning(false);
    }
  };

  const isStaleVersion =
    result !== null &&
    session.current_version_id !== null &&
    result.provenance.dataset_version_id !== session.current_version_id;

  return (
    <div className="space-y-6">
      {/* Configuration & Execution Controls */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3.5">
          <div className="flex items-center gap-2">
            <BarChart3 className="h-4 w-4 text-indigo-600" />
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Descriptive Analysis
              </h3>
              <p className="text-xs text-slate-500">
                Computes summary statistics, frequency distributions, cross-tabulations, correlations, and visualizations on{' '}
                <strong>{session.active_selection.selected_columns.length}</strong> selected variables.
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={handleRunDescriptive}
            disabled={isRunning || session.active_selection.selected_columns.length === 0}
            className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-semibold text-white shadow-xs transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isRunning ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Computing Statistics...
              </>
            ) : (
              <>
                <Play className="h-4 w-4" />
                Run Descriptive Analysis
              </>
            )}
          </button>
        </div>

        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            <label className="block text-xs font-medium text-slate-700">
              Top Categories per Variable
            </label>
            <input
              type="number"
              min={3}
              max={50}
              value={topNCategories}
              onChange={(e) => setTopNCategories(Math.max(3, Math.min(50, Number(e.target.value) || 10)))}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="flex items-end pb-1">
            <label className="flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={includeCharts}
                onChange={(e) => setIncludeCharts(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-indigo-600"
              />
              Generate Interactive Plotly Visuals
            </label>
          </div>

          <div className="flex items-end pb-1">
            <label className="flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={enableCrosstab}
                onChange={(e) => setEnableCrosstab(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-indigo-600"
              />
              Include Two-Way Cross-Tabulation
            </label>
          </div>
        </div>

        {enableCrosstab && (
          <div className="grid gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 text-xs sm:grid-cols-5">
            <div>
              <label className="block text-[11px] font-medium text-slate-600">Row Variable</label>
              <select
                value={ctRowVar}
                onChange={(e) => setCtRowVar(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
              >
                {allColumns.map((col) => (
                  <option key={col} value={col}>
                    {col}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-600">Column Variable</label>
              <select
                value={ctColVar}
                onChange={(e) => setCtColVar(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
              >
                {allColumns.map((col) => (
                  <option key={col} value={col}>
                    {col}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-600">
                Value Variable (Opt.)
              </label>
              <select
                value={ctValueVar}
                onChange={(e) => setCtValueVar(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
              >
                <option value="">None (Observation Count)</option>
                {numericColumns.map((col) => (
                  <option key={col} value={col}>
                    {col}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-600">Aggregation</label>
              <select
                value={ctAggFunc}
                disabled={!ctValueVar}
                onChange={(e) =>
                  setCtAggFunc(e.target.value as 'count' | 'mean' | 'sum' | 'median')
                }
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs disabled:opacity-50"
              >
                <option value="count">count</option>
                <option value="mean">mean</option>
                <option value="sum">sum</option>
                <option value="median">median</option>
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-600">Normalization</label>
              <select
                value={ctNormalize}
                onChange={(e) =>
                  setCtNormalize(e.target.value as 'none' | 'index' | 'columns' | 'all')
                }
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
              >
                <option value="none">none (raw)</option>
                <option value="index">row % (index)</option>
                <option value="columns">column %</option>
                <option value="all">total %</option>
              </select>
            </div>
          </div>
        )}
      </section>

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

      {isStaleVersion && (
        <div className="flex items-center gap-2.5 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
          <span>
            Displayed results were computed on version{' '}
            <code className="font-mono">{result.provenance.dataset_version_id}</code>, whereas active version is{' '}
            <code className="font-mono">{session.current_version_id}</code>. Re-run descriptive analysis to synchronize provenance before exporting.
          </span>
        </div>
      )}

      {result && (
        <div className="space-y-6">
          {/* Provenance Strip */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-emerald-50/60 px-4 py-2.5 text-xs text-emerald-900">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-emerald-600" />
              <span>
                Verified Version <code className="font-mono font-semibold">{result.provenance.dataset_version_id}</code> •{' '}
                {result.provenance.row_count_analyzed.toLocaleString()} rows ×{' '}
                {result.provenance.column_count_analyzed} cols
              </span>
            </div>
            <span className="font-mono text-[11px] text-emerald-800">
              SHA-256: {result.provenance.dataset_sha256.slice(0, 16)}…
            </span>
          </div>

          {/* Statistical Warnings */}
          {result.warnings.length > 0 && (
            <div className="space-y-2 rounded-2xl border border-amber-200 bg-amber-50/60 p-4">
              <p className="text-xs font-semibold text-amber-900">
                Diagnostic Notices ({result.warnings.length})
              </p>
              <ul className="space-y-1 text-xs text-amber-800">
                {result.warnings.map((w, idx) => (
                  <li key={`${w.code}-${idx}`}>
                    <span className="font-mono font-semibold">[{w.code}]</span>{' '}
                    {w.variable ? <strong>{w.variable}: </strong> : null}
                    {w.message}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Numeric Summary Statistics */}
          {result.numeric_summaries.length > 0 && (
            <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
              <div className="flex items-center gap-2">
                <Table2 className="h-4 w-4 text-indigo-600" />
                <h4 className="text-sm font-semibold text-slate-900">
                  Numeric Summary Moments ({result.numeric_summaries.length} variables)
                </h4>
              </div>

              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                    <tr>
                      <th className="px-3 py-2 text-left">Variable</th>
                      <th className="px-3 py-2 text-right">N</th>
                      <th className="px-3 py-2 text-right">Missing</th>
                      <th className="px-3 py-2 text-right">Mean</th>
                      <th className="px-3 py-2 text-right">SD</th>
                      <th className="px-3 py-2 text-right">Min</th>
                      <th className="px-3 py-2 text-right">Q25</th>
                      <th className="px-3 py-2 text-right">Median</th>
                      <th className="px-3 py-2 text-right">Q75</th>
                      <th className="px-3 py-2 text-right">Max</th>
                      <th className="px-3 py-2 text-right">IQR</th>
                      <th className="px-3 py-2 text-right">Skew</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {result.numeric_summaries.map((s) => (
                      <tr key={s.column} className="hover:bg-slate-50/70">
                        <td className="whitespace-nowrap px-3 py-2 font-mono font-semibold text-slate-900">
                          {s.column}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-700">
                          {s.count.toLocaleString()}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-500">
                          {s.missing.toLocaleString()}
                        </td>
                        <td className="px-3 py-2 text-right font-mono font-medium text-slate-900">
                          {fmt(s.mean)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-700">
                          {fmt(s.std)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-600">
                          {fmt(s.min_val)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-600">
                          {fmt(s.q25)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono font-medium text-indigo-700">
                          {fmt(s.median)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-600">
                          {fmt(s.q75)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-600">
                          {fmt(s.max_val)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-600">
                          {fmt(s.iqr)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-slate-600">
                          {fmt(s.skewness, 2)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {/* Categorical Frequency Tables */}
          {result.frequency_tables.length > 0 && (
            <section className="grid gap-4 md:grid-cols-2">
              {result.frequency_tables.map((ft) => (
                <div
                  key={ft.column}
                  className="space-y-2.5 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h4 className="font-mono text-xs font-semibold text-slate-900">
                        {ft.column}
                      </h4>
                      <p className="text-[11px] text-slate-500">
                        Valid: {ft.total_valid.toLocaleString()} • Missing:{' '}
                        {ft.missing.toLocaleString()} • Mode: {ft.mode_value ?? '—'}
                      </p>
                    </div>
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
                      {ft.unique_categories} categories
                    </span>
                  </div>

                  <div className="overflow-x-auto rounded-xl border border-slate-200">
                    <table className="min-w-full divide-y divide-slate-200 text-xs">
                      <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                        <tr>
                          <th className="px-3 py-1.5 text-left">Category</th>
                          <th className="px-3 py-1.5 text-right">Count</th>
                          <th className="px-3 py-1.5 text-right">Valid %</th>
                          <th className="px-3 py-1.5 text-right">Cum. %</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {ft.rows.map((row) => (
                          <tr key={row.category}>
                            <td className="max-w-[180px] truncate px-3 py-1.5 font-medium text-slate-800">
                              {row.category}
                            </td>
                            <td className="px-3 py-1.5 text-right font-mono text-slate-700">
                              {row.count.toLocaleString()}
                            </td>
                            <td className="px-3 py-1.5 text-right font-mono text-slate-700">
                              {row.pct.toFixed(1)}%
                            </td>
                            <td className="px-3 py-1.5 text-right font-mono text-slate-500">
                              {row.cumulative_pct.toFixed(1)}%
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}
            </section>
          )}

          {/* Two-Way Cross-Tabulation */}
          {result.crosstab && (
            <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Grid className="h-4 w-4 text-indigo-600" />
                  <h4 className="text-sm font-semibold text-slate-900">
                    Cross-Tabulation: {result.crosstab.row_variable} ×{' '}
                    {result.crosstab.col_variable} ({result.crosstab.agg_func})
                  </h4>
                </div>
                <span className="text-xs text-slate-500">
                  Valid n = {result.crosstab.valid_observations.toLocaleString()} • Normalize:{' '}
                  {result.crosstab.normalize}
                </span>
              </div>

              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50">
                    <tr>
                      <th className="px-3 py-2 text-left font-semibold text-slate-700">
                        {result.crosstab.row_variable}
                      </th>
                      {result.crosstab.col_headers.map((header) => (
                        <th
                          key={header}
                          className="px-3 py-2 text-right font-semibold text-slate-700"
                        >
                          {header}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {result.crosstab.rows.map((row, idx) => (
                      <tr key={idx}>
                        <td className="px-3 py-2 font-medium text-slate-900">
                          {String(row[result.crosstab!.row_variable] ?? '')}
                        </td>
                        {result.crosstab!.col_headers.map((header) => {
                          const cell = row[header];
                          return (
                            <td
                              key={header}
                              className="px-3 py-2 text-right font-mono text-slate-700"
                            >
                              {typeof cell === 'number' ? fmt(cell, 2) : String(cell ?? '—')}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {/* Correlation Matrices */}
          {(result.pearson_correlation || result.spearman_correlation) && (
            <div className="grid gap-6 lg:grid-cols-2">
              {result.pearson_correlation && (
                <CorrelationHeatmapTable spec={result.pearson_correlation} />
              )}
              {result.spearman_correlation && (
                <CorrelationHeatmapTable spec={result.spearman_correlation} />
              )}
            </div>
          )}

          {/* Interactive Plotly Charts */}
          {result.charts.length > 0 && (
            <section className="space-y-3">
              <h4 className="text-sm font-semibold text-slate-900">
                Exploratory Visualizations ({result.charts.length})
              </h4>
              <div className="grid gap-6 lg:grid-cols-2">
                {result.charts.map((chart) => (
                  <PlotlyChartCard key={chart.chart_id} spec={chart} />
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
