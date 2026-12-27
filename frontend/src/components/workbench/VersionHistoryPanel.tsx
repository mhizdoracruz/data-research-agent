'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  CheckSquare,
  GitBranch,
  History,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Square,
} from 'lucide-react';
import {
  listSessionVersions,
  ResearchApiError,
  rollbackSessionVersion,
} from '@/lib/session-api';
import type { DatasetSession, DatasetVersionRecord } from '@/types/research';

interface VersionHistoryPanelProps {
  session: DatasetSession;
  onSessionUpdated: (session: DatasetSession) => void;
}

export function VersionHistoryPanel({
  session,
  onSessionUpdated,
}: VersionHistoryPanelProps) {
  const [versions, setVersions] = useState<DatasetVersionRecord[]>(session.version_history);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [rollingBackId, setRollingBackId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusNote, setStatusNote] = useState<string | null>(null);

  useEffect(() => {
    setVersions(session.version_history);
  }, [session.session_id, session.version_history]);

  const handleRefresh = useCallback(async () => {
    setIsRefreshing(true);
    setErrorMsg(null);
    try {
      const res = await listSessionVersions(session.session_id);
      setVersions(res.versions);
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof ResearchApiError
          ? `[${err.code}] ${err.message}`
          : err instanceof Error
          ? err.message
          : 'Failed to refresh version lineage.'
      );
    } finally {
      setIsRefreshing(false);
    }
  }, [session.session_id]);

  const handleRollback = async (targetVersionId: string) => {
    if (rollingBackId || targetVersionId === session.current_version_id) return;
    setRollingBackId(targetVersionId);
    setErrorMsg(null);
    setStatusNote(null);
    try {
      const updatedSession = await rollbackSessionVersion(
        session.session_id,
        targetVersionId
      );
      onSessionUpdated(updatedSession);
      setStatusNote(`Active pointer restored to ${targetVersionId}. Prior snapshots remain preserved.`);
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof ResearchApiError
          ? `[${err.code}] ${err.message}`
          : err instanceof Error
          ? err.message
          : 'Version rollback failed.'
      );
    } finally {
      setRollingBackId(null);
    }
  };

  const orderedVersions = useMemo(() => [...versions].reverse(), [versions]);

  return (
    <aside className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-3.5">
        <div className="flex items-center gap-2">
          <History className="h-4 w-4 text-indigo-600" />
          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              Version History ({versions.length})
            </h3>
            <p className="text-[11px] text-slate-500">
              SHA-256 verified snapshots; rollback preserves complete transformation history.
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={handleRefresh}
          disabled={isRefreshing}
          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          title="Refresh lineage from server"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
          Sync
        </button>
      </div>

      {errorMsg && (
        <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
          <span>{errorMsg}</span>
        </div>
      )}

      {statusNote && (
        <div className="flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
          <span>{statusNote}</span>
        </div>
      )}

      {orderedVersions.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/60 p-6 text-center text-xs text-slate-500">
          No prepared dataset versions recorded yet. Apply an approved data cleaning plan to create a new version.
        </div>
      ) : (
        <ol className="space-y-3">
          {orderedVersions.map((ver) => {
            const isActive = ver.version_id === session.current_version_id;
            const isBaseline =
              ver.is_baseline || ver.version_id === session.baseline_version_id;
            const isRollingThis = rollingBackId === ver.version_id;

            return (
              <li
                key={ver.version_id}
                className={`rounded-xl border p-3.5 transition ${
                  isActive
                    ? 'border-indigo-300 bg-indigo-50/30 shadow-2xs'
                    : 'border-slate-200 bg-slate-50/40'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <GitBranch className="h-3.5 w-3.5 text-slate-500" />
                    <span className="font-mono text-xs font-semibold text-slate-900">
                      {ver.version_id}
                    </span>
                    {isActive && (
                      <span className="rounded-full bg-indigo-600 px-2 py-0.5 text-[10px] font-semibold text-white">
                        ACTIVE
                      </span>
                    )}
                    {isBaseline && (
                      <span className="rounded-full bg-slate-200 px-2 py-0.5 text-[10px] font-medium text-slate-700">
                        BASELINE
                      </span>
                    )}
                  </div>

                  {!isActive && (
                    <button
                      type="button"
                      onClick={() => handleRollback(ver.version_id)}
                      disabled={Boolean(rollingBackId)}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                    >
                      {isRollingThis ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <RotateCcw className="h-3 w-3" />
                      )}
                      Rollback
                    </button>
                  )}
                </div>

                <p className="mt-1.5 text-xs text-slate-700">{ver.operation_summary}</p>

                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2 text-[11px] text-slate-500">
                  <span>
                    {ver.row_count.toLocaleString()} rows × {ver.column_count} cols
                  </span>
                  <span
                    className="inline-flex items-center gap-1 font-mono text-emerald-700"
                    title={`Full SHA-256: ${ver.sha256_checksum}`}
                  >
                    <ShieldCheck className="h-3 w-3" />
                    {ver.sha256_checksum.slice(0, 12)}…
                  </span>
                </div>

                {ver.parent_version_id && (
                  <div className="mt-1 flex items-center gap-1 font-mono text-[10px] text-slate-400">
                    <span>parent: {ver.parent_version_id}</span>
                    <ArrowRight className="h-2.5 w-2.5" />
                    <span>{ver.version_id}</span>
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </aside>
  );
}
