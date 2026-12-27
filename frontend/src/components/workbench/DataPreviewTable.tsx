'use client';

import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Table as TableIcon,
} from 'lucide-react';
import { getSessionPreview, ResearchApiError } from '@/lib/session-api';
import type { DatasetPreviewPage } from '@/types/research';

interface DataPreviewTableProps {
  sessionId: string;
  versionKey: string | null;
  selectedColumns: string[];
}

export function DataPreviewTable({
  sessionId,
  versionKey,
  selectedColumns,
}: DataPreviewTableProps) {
  const [offset, setOffset] = useState(0);
  const [limit, setLimit] = useState(25);
  const [page, setPage] = useState<DatasetPreviewPage | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    setOffset(0);
  }, [sessionId, versionKey]);

  useEffect(() => {
    const controller = new AbortController();
    setIsLoading(true);
    setErrorMsg(null);

    getSessionPreview(sessionId, { offset, limit, signal: controller.signal })
      .then((res) => {
        setPage(res);
      })
      .catch((err: unknown) => {
        if ((err as Error)?.name === 'AbortError') return;
        setErrorMsg(
          err instanceof ResearchApiError
            ? `[${err.code}] ${err.message}`
            : err instanceof Error
            ? err.message
            : 'Failed to load dataset preview.'
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setIsLoading(false);
        }
      });

    return () => controller.abort();
  }, [sessionId, versionKey, offset, limit]);

  const totalRows = page?.total_rows ?? 0;
  const startRow = totalRows === 0 ? 0 : offset + 1;
  const endRow = Math.min(offset + limit, totalRows);
  const canPrev = offset > 0;
  const canNext = offset + limit < totalRows;

  return (
    <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <TableIcon className="h-4 w-4 text-slate-500" />
          <h3 className="text-sm font-semibold text-slate-900">Active Dataset Preview</h3>
          {page && (
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-600">
              Rows {startRow.toLocaleString()}–{endRow.toLocaleString()} of{' '}
              {totalRows.toLocaleString()}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 text-xs">
          <label htmlFor="preview-page-size" className="text-slate-500">
            Page size:
          </label>
          <select
            id="preview-page-size"
            value={limit}
            onChange={(e) => {
              setOffset(0);
              setLimit(Number(e.target.value));
            }}
            className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
          >
            <option value={15}>15</option>
            <option value={25}>25</option>
            <option value={50}>50</option>
            <option value={100}>100</option>
          </select>

          <div className="ml-2 flex items-center gap-1">
            <button
              type="button"
              disabled={!canPrev || isLoading}
              onClick={() => setOffset((prev) => Math.max(0, prev - limit))}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Prev
            </button>
            <button
              type="button"
              disabled={!canNext || isLoading}
              onClick={() => setOffset((prev) => prev + limit)}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {errorMsg && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
          <span>{errorMsg}</span>
        </div>
      )}

      <div className="relative overflow-x-auto rounded-xl border border-slate-200">
        {isLoading && (
          <div className="flex items-center justify-center gap-2 bg-slate-50/80 py-10 text-xs text-slate-600">
            <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
            Loading page...
          </div>
        )}

        {!isLoading && page && (
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50">
              <tr>
                <th className="w-12 px-3 py-2.5 font-mono text-[11px] font-medium text-slate-400">
                  #
                </th>
                {page.columns.map((col) => {
                  const active = selectedColumns.includes(col);
                  return (
                    <th
                      key={col}
                      className={`whitespace-nowrap px-3 py-2.5 font-semibold ${
                        active ? 'text-slate-900' : 'text-slate-400'
                      }`}
                    >
                      {col}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {page.rows.length === 0 ? (
                <tr>
                  <td
                    colSpan={page.columns.length + 1}
                    className="px-4 py-8 text-center text-slate-500"
                  >
                    No rows available in this slice.
                  </td>
                </tr>
              ) : (
                page.rows.map((row, idx) => (
                  <tr key={offset + idx} className="hover:bg-slate-50/80">
                    <td className="px-3 py-2 font-mono text-[11px] text-slate-400">
                      {offset + idx + 1}
                    </td>
                    {page.columns.map((col) => {
                      const raw = row[col];
                      const active = selectedColumns.includes(col);
                      const isNull = raw === null || raw === undefined || raw === '';
                      return (
                        <td
                          key={col}
                          className={`max-w-xs truncate whitespace-nowrap px-3 py-2 ${
                            active ? 'text-slate-800' : 'text-slate-400'
                          }`}
                          title={isNull ? 'NULL' : String(raw)}
                        >
                          {isNull ? (
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                              NULL
                            </span>
                          ) : (
                            String(raw)
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
