'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  CheckSquare,
  FileDiff,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Square,
  Trash2,
} from 'lucide-react';
import {
  applyCleaningPlan,
  getCleaningRecommendations,
  ResearchApiError,
} from '@/lib/session-api';
import type {
  CleaningPlanSpec,
  DeduplicationRule,
  CleaningRecommendation,
  DatasetSession,
  FormatStandardizationRule,
  FormatStrategy,
  MissingValueRule,
  MissingValueStrategy,
  OutlierRule,
  OutlierStrategy,
  PreparationResult,
  RecommendationItem,
} from '@/types/research';

interface CleaningStudioProps {
  session: DatasetSession;
  onSessionUpdated: (session: DatasetSession) => void;
}

const CONFIDENCE_BADGE: Record<RecommendationItem['confidence'], string> = {
  high: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  medium: 'bg-amber-50 text-amber-800 ring-amber-200',
  heuristic: 'bg-slate-100 text-slate-700 ring-slate-200',
};

export function CleaningStudio({
  session,
  onSessionUpdated,
}: CleaningStudioProps) {
  const columnNames = session.variable_profiles.map((v) => v.name);
  const numericColumns = session.variable_profiles
    .filter(
      (v) =>
        v.semantic_role === 'numeric_continuous' ||
        v.semantic_role === 'numeric_discrete'
    )
    .map((v) => v.name);

  const [recommendation, setRecommendation] = useState<CleaningRecommendation | null>(null);
  const [isLoadingRec, setIsLoadingRec] = useState(true);
  const [approvedIndices, setApprovedIndices] = useState<number[]>([]);

  // Custom user-authored rules
  const [enableDedup, setEnableDedup] = useState(false);
  const [dedupKeep, setDedupKeep] = useState<'first' | 'last'>('first');

  const [customMissingRules, setCustomMissingRules] = useState<MissingValueRule[]>([]);
  const [newMissingCol, setNewMissingCol] = useState(columnNames[0] ?? '');
  const [newMissingStrategy, setNewMissingStrategy] =
    useState<MissingValueStrategy>('impute_median');
  const [newMissingConstant, setNewMissingConstant] = useState('');

  const [customFormatRules, setCustomFormatRules] = useState<FormatStandardizationRule[]>([]);
  const [newFormatCol, setNewFormatCol] = useState(columnNames[0] ?? '');
  const [newFormatStrategy, setNewFormatStrategy] =
    useState<FormatStrategy>('strip_whitespace');

  const [customOutlierRules, setCustomOutlierRules] = useState<OutlierRule[]>([]);
  const [newOutlierCol, setNewOutlierCol] = useState(
    numericColumns[0] ?? columnNames[0] ?? ''
  );
  const [newOutlierStrategy, setNewOutlierStrategy] =
    useState<OutlierStrategy>('winsorize_iqr');
  const [newOutlierMultiplier, setNewOutlierMultiplier] = useState('1.5');

  const [isExecuting, setIsExecuting] = useState(false);
  const [lastResult, setLastResult] = useState<PreparationResult | null>(null);
  const [errorBanner, setErrorBanner] = useState<{ code: string; message: string } | null>(
    null
  );

  useEffect(() => {
    setNewMissingCol(columnNames[0] ?? '');
    setNewFormatCol(columnNames[0] ?? '');
    setNewOutlierCol(numericColumns[0] ?? columnNames[0] ?? '');
  }, [session.session_id]);

  const fetchRecommendations = useCallback(
    async (signal?: AbortSignal) => {
      setIsLoadingRec(true);
      setErrorBanner(null);
      try {
        const rec = await getCleaningRecommendations(session.session_id, signal);
        setRecommendation(rec);
        setApprovedIndices([]);
      } catch (err: unknown) {
        if ((err as Error)?.name === 'AbortError') return;
        setErrorBanner(
          err instanceof ResearchApiError
            ? { code: err.code, message: err.message }
            : {
                code: 'RECOMMENDATION_FAILED',
                message:
                  err instanceof Error
                    ? err.message
                    : 'Failed to load cleaning recommendations.',
              }
        );
      } finally {
        if (!signal?.aborted) {
          setIsLoadingRec(false);
        }
      }
    },
    [session.session_id]
  );

  useEffect(() => {
    const controller = new AbortController();
    fetchRecommendations(controller.signal);
    return () => controller.abort();
  }, [fetchRecommendations, session.current_version_id]);

  const toggleRecommendationIndex = (idx: number) => {
    setApprovedIndices((prev) =>
      prev.includes(idx) ? prev.filter((i) => i !== idx) : [...prev, idx]
    );
  };

  const buildApprovedPlan = (): CleaningPlanSpec => {
    let deduplication: DeduplicationRule | null = enableDedup
      ? { enabled: true, subset_columns: null, keep: dedupKeep }
      : null;

    const formatRules: FormatStandardizationRule[] = [...customFormatRules];
    const missingRules: MissingValueRule[] = [...customMissingRules];
    const outlierRules: OutlierRule[] = [...customOutlierRules];

    if (recommendation) {
      const suggested = recommendation.suggested_plan;
      for (const idx of approvedIndices) {
        const item = recommendation.items[idx];
        if (!item) continue;

        if (item.rule_category === 'deduplication') {
          deduplication = suggested.deduplication ?? {
            enabled: true,
            subset_columns: null,
            keep: 'first',
          };
        } else if (item.rule_category === 'format' && item.target_column) {
          const matched = suggested.format_rules?.find(
            (r) => r.column === item.target_column
          );
          formatRules.push(
            matched ?? {
              column: item.target_column,
              strategy: item.recommended_strategy as FormatStrategy,
            }
          );
        } else if (item.rule_category === 'missing_values' && item.target_column) {
          const matched = suggested.missing_rules?.find(
            (r) => r.column === item.target_column
          );
          const strat = item.recommended_strategy as MissingValueStrategy;
          const needsOrderConsent = [
            'forward_fill',
            'backward_fill',
            'linear_interpolate',
          ].includes(strat);
          missingRules.push(
            matched ?? {
              column: item.target_column,
              strategy: strat,
              approve_row_order_interpolation: needsOrderConsent,
            }
          );
        } else if (item.rule_category === 'outliers' && item.target_column) {
          const matched = suggested.outlier_rules?.find(
            (r) => r.column === item.target_column
          );
          outlierRules.push(
            matched ?? {
              column: item.target_column,
              strategy: item.recommended_strategy as OutlierStrategy,
              iqr_multiplier: 1.5,
            }
          );
        }
      }
    }

    return {
      deduplication,
      format_rules: formatRules,
      missing_rules: missingRules,
      outlier_rules: outlierRules,
      reset_to_baseline: false,
    };
  };

  const totalApprovedRules =
    approvedIndices.length +
    (enableDedup ? 1 : 0) +
    customFormatRules.length +
    customMissingRules.length +
    customOutlierRules.length;

  const handleExecutePlan = async () => {
    if (totalApprovedRules === 0 || isExecuting) return;
    setIsExecuting(true);
    setErrorBanner(null);

    try {
      const plan = buildApprovedPlan();
      const result = await applyCleaningPlan(session.session_id, plan);
      setLastResult(result);
      setApprovedIndices([]);
      setEnableDedup(false);
      setCustomFormatRules([]);
      setCustomMissingRules([]);
      setCustomOutlierRules([]);
      onSessionUpdated(result.session);
    } catch (err: unknown) {
      if (err instanceof ResearchApiError) {
        setErrorBanner({ code: err.code, message: err.message });
      } else {
        setErrorBanner({
          code: 'PREPARATION_FAILED',
          message:
            err instanceof Error ? err.message : 'Failed to execute cleaning plan.',
        });
      }
    } finally {
      setIsExecuting(false);
    }
  };

  const handleAddMissingRule = () => {
    if (!newMissingCol) return;
    const needsOrderConsent = [
      'forward_fill',
      'backward_fill',
      'linear_interpolate',
    ].includes(newMissingStrategy);

    const rule: MissingValueRule = {
      column: newMissingCol,
      strategy: newMissingStrategy,
      constant_value:
        newMissingStrategy === 'impute_constant' ? newMissingConstant : undefined,
      approve_row_order_interpolation: needsOrderConsent,
    };
    setCustomMissingRules((prev) => [...prev, rule]);
  };

  const handleAddFormatRule = () => {
    if (!newFormatCol) return;
    setCustomFormatRules((prev) => [
      ...prev,
      { column: newFormatCol, strategy: newFormatStrategy },
    ]);
  };

  const handleAddOutlierRule = () => {
    if (!newOutlierCol) return;
    const mult = Number(newOutlierMultiplier);
    setCustomOutlierRules((prev) => [
      ...prev,
      {
        column: newOutlierCol,
        strategy: newOutlierStrategy,
        iqr_multiplier: Number.isFinite(mult) && mult > 0 ? mult : 1.5,
      },
    ]);
  };

  return (
    <div className="space-y-6">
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

      {/* Evidence-Grounded Recommendations Requiring Explicit User Approval */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3.5">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-indigo-600" />
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Data Preparation — Diagnostic Recommendations
              </h3>
              <p className="text-xs text-slate-500">
                No transformation runs automatically. Check individual recommendations below to authorize execution.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {recommendation && recommendation.items.length > 0 && (
              <>
                <button
                  type="button"
                  onClick={() =>
                    setApprovedIndices(recommendation.items.map((_, idx) => idx))
                  }
                  className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Approve All ({recommendation.items.length})
                </button>
                <button
                  type="button"
                  onClick={() => setApprovedIndices([])}
                  disabled={approvedIndices.length === 0}
                  className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  Clear
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() => fetchRecommendations()}
              disabled={isLoadingRec}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isLoadingRec ? 'animate-spin' : ''}`} />
              Re-scan
            </button>
          </div>
        </div>

        {isLoadingRec ? (
          <div className="flex items-center justify-center gap-2 py-8 text-xs text-slate-500">
            <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
            Inspecting dataset anomalies, duplicates, and missingness...
          </div>
        ) : recommendation && recommendation.items.length === 0 ? (
          <div className="flex items-center gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-xs text-emerald-800">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
            <span>
              No automated anomalies flagged on active version{' '}
              <code className="font-mono">{recommendation.evaluated_version_id}</code>. You may still author custom cleaning rules below.
            </span>
          </div>
        ) : (
          <div className="space-y-3">
            {recommendation?.items.map((item, idx) => {
              const checked = approvedIndices.includes(idx);
              return (
                <div
                  key={`${item.rule_category}-${item.target_column ?? 'table'}-${idx}`}
                  onClick={() => toggleRecommendationIndex(idx)}
                  className={`cursor-pointer rounded-xl border p-4 transition ${
                    checked
                      ? 'border-indigo-300 bg-indigo-50/25 shadow-2xs'
                      : 'border-slate-200 bg-slate-50/40 hover:border-slate-300'
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex items-center gap-2.5">
                      {checked ? (
                        <CheckSquare className="h-4 w-4 shrink-0 text-indigo-600" />
                      ) : (
                        <Square className="h-4 w-4 shrink-0 text-slate-400" />
                      )}
                      <div>
                        <span className="text-xs font-semibold uppercase tracking-wide text-indigo-700">
                          {item.rule_category.replace('_', ' ')}
                        </span>
                        {item.target_column && (
                          <span className="ml-2 rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-xs font-medium text-slate-800">
                            {item.target_column}
                          </span>
                        )}
                        <span className="ml-2 font-mono text-xs text-slate-600">
                          → {item.recommended_strategy}
                        </span>
                      </div>
                    </div>

                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${
                        CONFIDENCE_BADGE[item.confidence]
                      }`}
                    >
                      {item.confidence} confidence
                    </span>
                  </div>

                  <p className="mt-2 text-xs text-slate-700">{item.rationale}</p>

                  <div className="mt-2 grid gap-2 border-t border-slate-100 pt-2 text-[11px] text-slate-500 sm:grid-cols-2">
                    <div>
                      <span className="font-medium text-slate-600">Evidence:</span>{' '}
                      {item.evidence}
                    </div>
                    <div>
                      <span className="font-medium text-slate-600">Limitations:</span>{' '}
                      {item.limitations}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Custom User-Authored Cleaning Rules */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="border-b border-slate-100 pb-3">
          <h3 className="text-sm font-semibold text-slate-900">
            Custom Transformation Rules
          </h3>
          <p className="text-xs text-slate-500">
            Explicitly specify deduplication, missing-value imputation, format standardization, or outlier bounds.
          </p>
        </div>

        {/* Deduplication Row */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/50 px-3.5 py-2.5 text-xs">
          <label className="flex cursor-pointer items-center gap-2 font-medium text-slate-800">
            <input
              type="checkbox"
              checked={enableDedup}
              onChange={(e) => setEnableDedup(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300 text-indigo-600"
            />
            Drop Exact Duplicate Rows
          </label>
          <div className="flex items-center gap-2">
            <span className="text-slate-500">Keep:</span>
            <select
              value={dedupKeep}
              disabled={!enableDedup}
              onChange={(e) => setDedupKeep(e.target.value as 'first' | 'last')}
              className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs disabled:opacity-50"
            >
              <option value="first">first occurrence</option>
              <option value="last">last occurrence</option>
            </select>
          </div>
        </div>

        {/* Missing Values Builder */}
        <div className="space-y-2 rounded-xl border border-slate-200 p-3.5 text-xs">
          <p className="font-medium text-slate-800">Add Missing-Value Rule</p>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={newMissingCol}
              onChange={(e) => setNewMissingCol(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              {columnNames.map((col) => (
                <option key={col} value={col}>
                  {col}
                </option>
              ))}
            </select>
            <select
              value={newMissingStrategy}
              onChange={(e) =>
                setNewMissingStrategy(e.target.value as MissingValueStrategy)
              }
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="impute_mean">impute_mean</option>
              <option value="impute_median">impute_median</option>
              <option value="impute_mode">impute_mode</option>
              <option value="impute_constant">impute_constant</option>
              <option value="drop_rows">drop_rows</option>
              <option value="forward_fill">forward_fill</option>
              <option value="backward_fill">backward_fill</option>
              <option value="linear_interpolate">linear_interpolate</option>
            </select>
            {newMissingStrategy === 'impute_constant' && (
              <input
                type="text"
                value={newMissingConstant}
                onChange={(e) => setNewMissingConstant(e.target.value)}
                placeholder="Constant value..."
                className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              />
            )}
            <button
              type="button"
              onClick={handleAddMissingRule}
              className="inline-flex items-center gap-1 rounded-lg bg-slate-800 px-3 py-1.5 font-medium text-white hover:bg-slate-700"
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </button>
          </div>
          {customMissingRules.length > 0 && (
            <ul className="mt-2 space-y-1">
              {customMissingRules.map((r, i) => (
                <li
                  key={`${r.column}-${r.strategy}-${i}`}
                  className="flex items-center justify-between rounded-lg bg-slate-100 px-2.5 py-1 font-mono text-[11px]"
                >
                  <span>
                    {r.column}: {r.strategy}
                    {r.constant_value !== undefined ? ` (${String(r.constant_value)})` : ''}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setCustomMissingRules((prev) => prev.filter((_, idx) => idx !== i))
                    }
                    className="text-rose-600 hover:text-rose-800"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Format Standardization Builder */}
        <div className="space-y-2 rounded-xl border border-slate-200 p-3.5 text-xs">
          <p className="font-medium text-slate-800">Add Format Standardization Rule</p>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={newFormatCol}
              onChange={(e) => setNewFormatCol(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              {columnNames.map((col) => (
                <option key={col} value={col}>
                  {col}
                </option>
              ))}
            </select>
            <select
              value={newFormatStrategy}
              onChange={(e) => setNewFormatStrategy(e.target.value as FormatStrategy)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="strip_whitespace">strip_whitespace</option>
              <option value="lowercase">lowercase</option>
              <option value="uppercase">uppercase</option>
              <option value="titlecase">titlecase</option>
              <option value="to_numeric">to_numeric</option>
              <option value="to_datetime_iso">to_datetime_iso</option>
            </select>
            <button
              type="button"
              onClick={handleAddFormatRule}
              className="inline-flex items-center gap-1 rounded-lg bg-slate-800 px-3 py-1.5 font-medium text-white hover:bg-slate-700"
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </button>
          </div>
          {customFormatRules.length > 0 && (
            <ul className="mt-2 space-y-1">
              {customFormatRules.map((r, i) => (
                <li
                  key={`${r.column}-${r.strategy}-${i}`}
                  className="flex items-center justify-between rounded-lg bg-slate-100 px-2.5 py-1 font-mono text-[11px]"
                >
                  <span>
                    {r.column}: {r.strategy}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setCustomFormatRules((prev) => prev.filter((_, idx) => idx !== i))
                    }
                    className="text-rose-600 hover:text-rose-800"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Outlier Builder */}
        <div className="space-y-2 rounded-xl border border-slate-200 p-3.5 text-xs">
          <p className="font-medium text-slate-800">Add Outlier Treatment Rule</p>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={newOutlierCol}
              onChange={(e) => setNewOutlierCol(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              {(numericColumns.length > 0 ? numericColumns : columnNames).map((col) => (
                <option key={col} value={col}>
                  {col}
                </option>
              ))}
            </select>
            <select
              value={newOutlierStrategy}
              onChange={(e) => setNewOutlierStrategy(e.target.value as OutlierStrategy)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="winsorize_iqr">winsorize_iqr</option>
              <option value="remove_iqr_rows">remove_iqr_rows</option>
            </select>
            <input
              type="number"
              step="0.1"
              min="0.5"
              max="10"
              value={newOutlierMultiplier}
              onChange={(e) => setNewOutlierMultiplier(e.target.value)}
              className="w-20 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              title="IQR Multiplier"
            />
            <button
              type="button"
              onClick={handleAddOutlierRule}
              className="inline-flex items-center gap-1 rounded-lg bg-slate-800 px-3 py-1.5 font-medium text-white hover:bg-slate-700"
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </button>
          </div>
          {customOutlierRules.length > 0 && (
            <ul className="mt-2 space-y-1">
              {customOutlierRules.map((r, i) => (
                <li
                  key={`${r.column}-${r.strategy}-${i}`}
                  className="flex items-center justify-between rounded-lg bg-slate-100 px-2.5 py-1 font-mono text-[11px]"
                >
                  <span>
                    {r.column}: {r.strategy} (IQR × {r.iqr_multiplier ?? 1.5})
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setCustomOutlierRules((prev) => prev.filter((_, idx) => idx !== i))
                    }
                    className="text-rose-600 hover:text-rose-800"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Execute Approved Plan Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
          <div className="flex items-center gap-2 text-xs text-slate-600">
            <ShieldAlert className="h-4 w-4 text-indigo-600" />
            <span>
              <strong>{totalApprovedRules}</strong> user-approved rule
              {totalApprovedRules === 1 ? '' : 's'} staged for new dataset version
            </span>
          </div>

          <button
            type="button"
            disabled={totalApprovedRules === 0 || isExecuting}
            onClick={handleExecutePlan}
            className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-semibold text-white shadow-xs transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {isExecuting ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Saving Dataset Version...
              </>
            ) : (
              <>
                <Play className="h-4 w-4" />
                Execute Approved Cleaning Plan
              </>
            )}
          </button>
        </div>
      </section>

      {/* Before / After Audit Diff Report */}
      {lastResult && (
        <section className="space-y-4 rounded-2xl border border-emerald-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <div className="flex items-center gap-2">
              <FileDiff className="h-4 w-4 text-emerald-600" />
              <div>
                <h3 className="text-sm font-semibold text-slate-900">
                  Preparation Audit Diff ({lastResult.diff.input_version_id} →{' '}
                  {lastResult.diff.output_version_id})
                </h3>
                <p className="font-mono text-[11px] text-slate-500">
                  Output SHA-256: {lastResult.diff.output_sha256}
                </p>
              </div>
            </div>
            <span className="rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700 ring-1 ring-emerald-200">
              Snapshot Committed
            </span>
          </div>

          <div className="grid gap-3 sm:grid-cols-4">
            <div className="rounded-xl bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Rows (Before → After)</p>
              <p className="mt-0.5 text-sm font-semibold text-slate-900">
                {lastResult.diff.rows_before.toLocaleString()} →{' '}
                {lastResult.diff.rows_after.toLocaleString()}
              </p>
            </div>
            <div className="rounded-xl bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Nulls (Before → After)</p>
              <p className="mt-0.5 text-sm font-semibold text-slate-900">
                {lastResult.diff.total_nulls_before.toLocaleString()} →{' '}
                {lastResult.diff.total_nulls_after.toLocaleString()}
              </p>
            </div>
            <div className="rounded-xl bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Imputed / Converted Cells</p>
              <p className="mt-0.5 text-sm font-semibold text-indigo-700">
                {lastResult.diff.total_imputed_cells.toLocaleString()} /{' '}
                {lastResult.diff.total_converted_cells.toLocaleString()}
              </p>
            </div>
            <div className="rounded-xl bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Duplicates Removed</p>
              <p className="mt-0.5 text-sm font-semibold text-slate-900">
                {lastResult.diff.duplicate_rows_removed.toLocaleString()}
              </p>
            </div>
          </div>

          {lastResult.diff.column_diffs.length > 0 && (
            <div className="overflow-x-auto rounded-xl border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                  <tr>
                    <th className="px-3 py-2">Column</th>
                    <th className="px-3 py-2">Nulls</th>
                    <th className="px-3 py-2">Imputed</th>
                    <th className="px-3 py-2">Modified</th>
                    <th className="px-3 py-2">Action Summary</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {lastResult.diff.column_diffs.map((cd) => (
                    <tr key={cd.column}>
                      <td className="px-3 py-2 font-mono font-medium text-slate-900">
                        {cd.column}
                      </td>
                      <td className="px-3 py-2 text-slate-600">
                        {cd.nulls_before} → {cd.nulls_after}
                      </td>
                      <td className="px-3 py-2 text-slate-600">{cd.imputed_cells}</td>
                      <td className="px-3 py-2 text-slate-600">{cd.modified_cells}</td>
                      <td className="px-3 py-2 text-slate-700">{cd.action_summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
