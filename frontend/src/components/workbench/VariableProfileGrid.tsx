'use client';

import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  CalendarRange,
  CheckSquare,
  Filter,
  Loader2,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Square,
  X,
} from 'lucide-react';
import { ResearchApiError, updateSessionSelection } from '@/lib/session-api';
import type { DatasetSession, SemanticRole, VariableProfile } from '@/types/research';

interface VariableProfileGridProps {
  session: DatasetSession;
  onSessionUpdated: (session: DatasetSession) => void;
}

const ROLE_BADGE_STYLES: Record<SemanticRole, string> = {
  numeric_continuous: 'bg-indigo-50 text-indigo-700 ring-indigo-200',
  numeric_discrete: 'bg-sky-50 text-sky-700 ring-sky-200',
  categorical: 'bg-amber-50 text-amber-800 ring-amber-200',
  temporal: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  boolean: 'bg-purple-50 text-purple-700 ring-purple-200',
  identifier_or_text: 'bg-slate-100 text-slate-700 ring-slate-200',
};

function formatNumber(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return Math.abs(val) >= 1000
    ? val.toLocaleString(undefined, { maximumFractionDigits: 2 })
    : val.toFixed(2);
}

function normalizeCategoryFilters(
  raw: Record<string, string[]> | undefined | null
): Record<string, string[]> {
  if (!raw) return {};
  const cleaned: Record<string, string[]> = {};
  for (const [col, vals] of Object.entries(raw)) {
    const uniqueVals = Array.from(new Set(vals.map((v) => v.trim()).filter(Boolean)));
    if (uniqueVals.length > 0) {
      cleaned[col] = uniqueVals;
    }
  }
  return cleaned;
}

function areFiltersEqual(
  a: Record<string, string[]>,
  b: Record<string, string[]>
): boolean {
  const keysA = Object.keys(a);
  const keysB = Object.keys(b);
  if (keysA.length !== keysB.length) return false;
  for (const key of keysA) {
    const valsA = a[key] ?? [];
    const valsB = b[key] ?? [];
    if (valsA.length !== valsB.length) return false;
    if (valsA.some((v) => !valsB.includes(v))) return false;
  }
  return true;
}

export function VariableProfileGrid({
  session,
  onSessionUpdated,
}: VariableProfileGridProps) {
  const categoricalProfiles = useMemo(
    () =>
      session.variable_profiles.filter(
        (p) => p.semantic_role === 'categorical' || p.semantic_role === 'boolean'
      ),
    [session.variable_profiles]
  );

  const temporalProfiles = useMemo(
    () => session.variable_profiles.filter((p) => p.semantic_role === 'temporal'),
    [session.variable_profiles]
  );

  const [selectedCols, setSelectedCols] = useState<string[]>(
    session.active_selection.selected_columns
  );
  const [categoryFilters, setCategoryFilters] = useState<Record<string, string[]>>(() =>
    normalizeCategoryFilters(session.active_selection.category_filters)
  );
  const [minYearInput, setMinYearInput] = useState<string>(
    session.active_selection.min_year !== null &&
      session.active_selection.min_year !== undefined
      ? String(session.active_selection.min_year)
      : ''
  );
  const [maxYearInput, setMaxYearInput] = useState<string>(
    session.active_selection.max_year !== null &&
      session.active_selection.max_year !== undefined
      ? String(session.active_selection.max_year)
      : ''
  );

  const [showFilterDrawer, setShowFilterDrawer] = useState<boolean>(() => {
    const hasCat =
      Object.keys(normalizeCategoryFilters(session.active_selection.category_filters))
        .length > 0;
    const hasYear =
      session.active_selection.min_year !== null ||
      session.active_selection.max_year !== null;
    return hasCat || hasYear;
  });
  const [activeFilterCol, setActiveFilterCol] = useState<string>(
    categoricalProfiles[0]?.name ?? ''
  );
  const [customCategoryInput, setCustomCategoryInput] = useState<string>('');

  const [isSaving, setIsSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    setSelectedCols(session.active_selection.selected_columns);
    const normalized = normalizeCategoryFilters(session.active_selection.category_filters);
    setCategoryFilters(normalized);
    setMinYearInput(
      session.active_selection.min_year !== null &&
        session.active_selection.min_year !== undefined
        ? String(session.active_selection.min_year)
        : ''
    );
    setMaxYearInput(
      session.active_selection.max_year !== null &&
        session.active_selection.max_year !== undefined
        ? String(session.active_selection.max_year)
        : ''
    );
    if (
      Object.keys(normalized).length > 0 ||
      session.active_selection.min_year !== null ||
      session.active_selection.max_year !== null
    ) {
      setShowFilterDrawer(true);
    }
  }, [session.session_id, session.active_selection]);

  useEffect(() => {
    if (
      categoricalProfiles.length > 0 &&
      !categoricalProfiles.some((p) => p.name === activeFilterCol)
    ) {
      setActiveFilterCol(categoricalProfiles[0].name);
    }
  }, [categoricalProfiles, activeFilterCol]);

  const allColumnNames = session.variable_profiles.map((p) => p.name);

  const parsedMinYear = minYearInput.trim() !== '' ? Number(minYearInput.trim()) : null;
  const parsedMaxYear = maxYearInput.trim() !== '' ? Number(maxYearInput.trim()) : null;

  const savedNormalizedFilters = normalizeCategoryFilters(
    session.active_selection.category_filters
  );
  const savedMinYear = session.active_selection.min_year ?? null;
  const savedMaxYear = session.active_selection.max_year ?? null;

  const hasUnsavedChanges =
    selectedCols.length !== session.active_selection.selected_columns.length ||
    selectedCols.some((c) => !session.active_selection.selected_columns.includes(c)) ||
    !areFiltersEqual(categoryFilters, savedNormalizedFilters) ||
    parsedMinYear !== savedMinYear ||
    parsedMaxYear !== savedMaxYear;

  const activeFilterCount =
    Object.values(categoryFilters).reduce((acc, arr) => acc + arr.length, 0) +
    (parsedMinYear !== null ? 1 : 0) +
    (parsedMaxYear !== null ? 1 : 0);

  const toggleColumn = (colName: string) => {
    setSelectedCols((prev) =>
      prev.includes(colName) ? prev.filter((c) => c !== colName) : [...prev, colName]
    );
  };

  const toggleCategoryValue = (colName: string, value: string) => {
    setCategoryFilters((prev) => {
      const current = prev[colName] ?? [];
      const exists = current.includes(value);
      const nextVals = exists
        ? current.filter((v) => v !== value)
        : [...current, value];
      const next = { ...prev };
      if (nextVals.length === 0) {
        delete next[colName];
      } else {
        next[colName] = nextVals;
      }
      return next;
    });
  };

  const handleAddCustomCategories = () => {
    if (!activeFilterCol || !customCategoryInput.trim()) return;
    const entries = customCategoryInput
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    if (entries.length === 0) return;

    setCategoryFilters((prev) => {
      const existing = prev[activeFilterCol] ?? [];
      const merged = Array.from(new Set([...existing, ...entries]));
      return { ...prev, [activeFilterCol]: merged };
    });
    setCustomCategoryInput('');
  };

  const handleClearAllFilters = () => {
    setCategoryFilters({});
    setMinYearInput('');
    setMaxYearInput('');
  };

  const handleResetDraft = () => {
    setSelectedCols(session.active_selection.selected_columns);
    setCategoryFilters(savedNormalizedFilters);
    setMinYearInput(savedMinYear !== null ? String(savedMinYear) : '');
    setMaxYearInput(savedMaxYear !== null ? String(savedMaxYear) : '');
    setErrorMsg(null);
  };

  const handleApplySelection = async () => {
    if (selectedCols.length === 0 || isSaving) return;
    setErrorMsg(null);

    if (
      (parsedMinYear !== null && !Number.isInteger(parsedMinYear)) ||
      (parsedMaxYear !== null && !Number.isInteger(parsedMaxYear))
    ) {
      setErrorMsg('Start Year and End Year must be valid whole calendar years (e.g., 2000).');
      return;
    }

    if (
      parsedMinYear !== null &&
      parsedMaxYear !== null &&
      parsedMinYear > parsedMaxYear
    ) {
      setErrorMsg('Start Year cannot be greater than End Year.');
      return;
    }

    setIsSaving(true);
    try {
      const updated = await updateSessionSelection(session.session_id, {
        selected_columns: selectedCols,
        category_filters: normalizeCategoryFilters(categoryFilters),
        min_year: parsedMinYear,
        max_year: parsedMaxYear,
      });
      onSessionUpdated(updated);
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof ResearchApiError
          ? `[${err.code}] ${err.message}`
          : err instanceof Error
          ? err.message
          : 'Failed to update variable selection and cohort filters.'
      );
    } finally {
      setIsSaving(false);
    }
  };

  const inspectedCategoryProfile = categoricalProfiles.find(
    (p) => p.name === activeFilterCol
  );

  return (
    <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <h3 className="text-sm font-semibold text-slate-900">
            Explore Data — Schema & Variable Profiles ({selectedCols.length} of{' '}
            {allColumnNames.length} selected)
          </h3>
          <p className="text-xs text-slate-500">
            Select active variables and optional cohort/year filters for downstream analysis and reporting.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setShowFilterDrawer((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
              showFilterDrawer || activeFilterCount > 0
                ? 'border-indigo-300 bg-indigo-50 text-indigo-700'
                : 'border-slate-200 text-slate-700 hover:bg-slate-50'
            }`}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            Cohort & Row Filters
            {activeFilterCount > 0 && (
              <span className="rounded-full bg-indigo-600 px-1.5 py-0.2 text-[10px] font-semibold text-white">
                {activeFilterCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setSelectedCols(allColumnNames)}
            className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Select All
          </button>
          <button
            type="button"
            onClick={handleResetDraft}
            disabled={!hasUnsavedChanges}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
          >
            <RotateCcw className="h-3 w-3" />
            Reset
          </button>
          <button
            type="button"
            onClick={handleApplySelection}
            disabled={!hasUnsavedChanges || selectedCols.length === 0 || isSaving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {isSaving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Filter className="h-3.5 w-3.5" />
            )}
            Save Variable Selection
          </button>
        </div>
      </div>

      {/* Interactive Cohort & Row Filter Drawer */}
      {showFilterDrawer && (
        <div className="space-y-4 rounded-xl border border-indigo-100 bg-slate-50/80 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="h-3.5 w-3.5 text-indigo-600" />
              <span className="text-xs font-semibold text-slate-900">
                Subgroup & Cohort Slicing
              </span>
              <span className="text-[11px] text-slate-500">
                (Rows matching all active filters are included when saved)
              </span>
            </div>
            {activeFilterCount > 0 && (
              <button
                type="button"
                onClick={handleClearAllFilters}
                className="text-xs font-medium text-rose-600 hover:text-rose-700"
              >
                Clear All Filters
              </button>
            )}
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            {/* Categorical Cohort Filter Builder */}
            <div className="space-y-2.5 rounded-xl border border-slate-200 bg-white p-3.5 lg:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="text-xs font-medium text-slate-700">
                  Filter by Categorical Cohort
                </label>
                {categoricalProfiles.length > 0 && (
                  <select
                    value={activeFilterCol}
                    onChange={(e) => setActiveFilterCol(e.target.value)}
                    className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 font-mono text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
                  >
                    {categoricalProfiles.map((cp) => (
                      <option key={cp.name} value={cp.name}>
                        {cp.name} ({cp.unique_count} levels)
                      </option>
                    ))}
                  </select>
                )}
              </div>

              {categoricalProfiles.length === 0 ? (
                <p className="text-xs text-slate-400">
                  No categorical or boolean variables detected in this dataset.
                </p>
              ) : (
                <>
                  {inspectedCategoryProfile &&
                    inspectedCategoryProfile.top_categories.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 pt-1">
                        {inspectedCategoryProfile.top_categories.map((cat) => {
                          const isSelectedVal = (
                            categoryFilters[inspectedCategoryProfile.name] ?? []
                          ).includes(cat.value);
                          return (
                            <button
                              key={cat.value}
                              type="button"
                              onClick={() =>
                                toggleCategoryValue(
                                  inspectedCategoryProfile.name,
                                  cat.value
                                )
                              }
                              className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition ${
                                isSelectedVal
                                  ? 'bg-indigo-600 text-white shadow-2xs'
                                  : 'border border-slate-200 bg-slate-50 text-slate-700 hover:border-indigo-300 hover:bg-indigo-50'
                              }`}
                            >
                              <span>{cat.value}</span>
                              <span
                                className={
                                  isSelectedVal ? 'text-indigo-200' : 'text-slate-400'
                                }
                              >
                                ({cat.count})
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    )}

                  {/* Custom Category Entry for High-Cardinality Columns */}
                  <div className="flex items-center gap-2 pt-1">
                    <input
                      type="text"
                      value={customCategoryInput}
                      onChange={(e) => setCustomCategoryInput(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          handleAddCustomCategories();
                        }
                      }}
                      placeholder={`Add value(s) for ${activeFilterCol} (comma-separated)...`}
                      className="flex-1 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                    />
                    <button
                      type="button"
                      onClick={handleAddCustomCategories}
                      disabled={!customCategoryInput.trim()}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-40"
                    >
                      <Plus className="h-3.5 w-3.5" />
                      Add
                    </button>
                  </div>
                </>
              )}
            </div>

            {/* Temporal Year Bounds */}
            <div className="space-y-2.5 rounded-xl border border-slate-200 bg-white p-3.5">
              <div className="flex items-center gap-1.5">
                <CalendarRange className="h-3.5 w-3.5 text-emerald-600" />
                <label className="text-xs font-medium text-slate-700">
                  Year Range Filter (Optional)
                </label>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <span className="block text-[11px] text-slate-500">From Year</span>
                  <input
                    type="number"
                    value={minYearInput}
                    onChange={(e) => setMinYearInput(e.target.value)}
                    placeholder="e.g., 2000"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5 font-mono text-xs text-slate-900 placeholder:font-sans placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                  />
                </div>
                <div>
                  <span className="block text-[11px] text-slate-500">To Year</span>
                  <input
                    type="number"
                    value={maxYearInput}
                    onChange={(e) => setMaxYearInput(e.target.value)}
                    placeholder="e.g., 2026"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5 font-mono text-xs text-slate-900 placeholder:font-sans placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              </div>

              {temporalProfiles.length > 0 ? (
                <p className="text-[11px] text-slate-500">
                  Detected range ({temporalProfiles[0].name}):{' '}
                  <span className="font-mono">
                    {temporalProfiles[0].earliest_timestamp ?? '—'} →{' '}
                    {temporalProfiles[0].latest_timestamp ?? '—'}
                  </span>
                </p>
              ) : (
                <p className="text-[11px] text-slate-400">
                  Applies to any year or timestamp column when present.
                </p>
              )}
            </div>
          </div>

          {/* Active Cohort & Year Filter Chips */}
          {activeFilterCount > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 border-t border-slate-200/80 pt-3">
              <span className="text-[11px] font-medium text-slate-600">Active filters:</span>
              {Object.entries(categoryFilters).map(([col, vals]) =>
                vals.map((val) => (
                  <span
                    key={`${col}:${val}`}
                    className="inline-flex items-center gap-1 rounded-full bg-indigo-100/80 px-2.5 py-0.5 text-[11px] font-medium text-indigo-900"
                  >
                    <span className="font-mono">{col}</span> = {val}
                    <button
                      type="button"
                      onClick={() => toggleCategoryValue(col, val)}
                      className="rounded-full p-0.5 hover:bg-indigo-200"
                      aria-label={`Remove ${col} = ${val}`}
                    >
                      <X className="h-2.5 w-2.5" />
                    </button>
                  </span>
                ))
              )}
              {parsedMinYear !== null && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100/80 px-2.5 py-0.5 text-[11px] font-medium text-emerald-900">
                  Year ≥ {parsedMinYear}
                  <button
                    type="button"
                    onClick={() => setMinYearInput('')}
                    className="rounded-full p-0.5 hover:bg-emerald-200"
                    aria-label="Remove minimum year filter"
                  >
                    <X className="h-2.5 w-2.5" />
                  </button>
                </span>
              )}
              {parsedMaxYear !== null && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100/80 px-2.5 py-0.5 text-[11px] font-medium text-emerald-900">
                  Year ≤ {parsedMaxYear}
                  <button
                    type="button"
                    onClick={() => setMaxYearInput('')}
                    className="rounded-full p-0.5 hover:bg-emerald-200"
                    aria-label="Remove maximum year filter"
                  >
                    <X className="h-2.5 w-2.5" />
                  </button>
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {errorMsg && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
          <span>{errorMsg}</span>
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {session.variable_profiles.map((profile: VariableProfile) => {
          const isChecked = selectedCols.includes(profile.name);
          const isNumeric =
            profile.semantic_role === 'numeric_continuous' ||
            profile.semantic_role === 'numeric_discrete';
          const activeCohortVals = categoryFilters[profile.name] ?? [];

          return (
            <div
              key={profile.name}
              onClick={() => toggleColumn(profile.name)}
              className={`cursor-pointer rounded-xl border p-3.5 transition ${
                isChecked
                  ? 'border-indigo-300 bg-indigo-50/20 shadow-2xs'
                  : 'border-slate-200 bg-slate-50/40 opacity-75 hover:opacity-100'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  {isChecked ? (
                    <CheckSquare className="h-4 w-4 shrink-0 text-indigo-600" />
                  ) : (
                    <Square className="h-4 w-4 shrink-0 text-slate-400" />
                  )}
                  <span
                    className="truncate text-sm font-semibold text-slate-900"
                    title={profile.name}
                  >
                    {profile.name}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  {activeCohortVals.length > 0 && (
                    <span className="rounded-full bg-indigo-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                      {activeCohortVals.length} filtered
                    </span>
                  )}
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${
                      ROLE_BADGE_STYLES[profile.semantic_role]
                    }`}
                  >
                    {profile.semantic_role}
                  </span>
                </div>
              </div>

              <div className="mt-2.5 flex items-center justify-between text-[11px] text-slate-500">
                <span>dtype: {profile.pandas_dtype}</span>
                <span>{profile.unique_count.toLocaleString()} unique</span>
              </div>

              {/* Missingness bar */}
              <div className="mt-2">
                <div className="flex justify-between text-[11px]">
                  <span className="text-slate-500">Completeness</span>
                  <span
                    className={
                      profile.missing_count > 0
                        ? 'font-medium text-amber-700'
                        : 'text-slate-600'
                    }
                  >
                    {profile.missing_count > 0
                      ? `${profile.missing_count} missing (${profile.missing_pct.toFixed(1)}%)`
                      : '100% complete'}
                  </span>
                </div>
                <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                  <div
                    className={`h-full rounded-full ${
                      profile.missing_pct > 20
                        ? 'bg-amber-500'
                        : profile.missing_pct > 0
                        ? 'bg-sky-500'
                        : 'bg-emerald-500'
                    }`}
                    style={{
                      width: `${Math.max(0, Math.min(100, 100 - profile.missing_pct))}%`,
                    }}
                  />
                </div>
              </div>

              {/* Role-specific quick summary */}
              <div className="mt-2.5 border-t border-slate-100 pt-2 text-[11px] text-slate-600">
                {isNumeric ? (
                  <div className="grid grid-cols-3 gap-1">
                    <div>
                      <span className="text-slate-400">Mean:</span>{' '}
                      {formatNumber(profile.mean)}
                    </div>
                    <div>
                      <span className="text-slate-400">Med:</span>{' '}
                      {formatNumber(profile.median)}
                    </div>
                    <div>
                      <span className="text-slate-400">SD:</span>{' '}
                      {formatNumber(profile.std)}
                    </div>
                  </div>
                ) : profile.semantic_role === 'temporal' ? (
                  <div className="truncate">
                    <span className="text-slate-400">Range:</span>{' '}
                    {profile.earliest_timestamp ?? '—'} →{' '}
                    {profile.latest_timestamp ?? '—'}
                  </div>
                ) : profile.top_categories.length > 0 ? (
                  <div className="truncate">
                    <span className="text-slate-400">Top:</span>{' '}
                    {profile.top_categories
                      .slice(0, 3)
                      .map((c) => `${c.value} (${c.count})`)
                      .join(', ')}
                  </div>
                ) : (
                  <div className="truncate text-slate-400">
                    Samples:{' '}
                    {profile.sample_values.slice(0, 3).map(String).join(', ') || '—'}
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
