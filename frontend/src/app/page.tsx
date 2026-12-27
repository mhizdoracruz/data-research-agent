'use client';

import React, { useEffect, useState } from 'react';
import {
  BarChart3,
  Database,
  FileCheck2,
  GitBranch,
  Layers,
  LogOut,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { AuthGate } from '@/components/auth/AuthGate';
import { CleaningStudio } from '@/components/workbench/CleaningStudio';
import { DataPreviewTable } from '@/components/workbench/DataPreviewTable';
import { DescriptivePanel } from '@/components/workbench/DescriptivePanel';
import { InferentialPanel } from '@/components/workbench/InferentialPanel';
import { ReportExportCenter } from '@/components/workbench/ReportExportCenter';
import { SessionIngest } from '@/components/workbench/SessionIngest';
import { VariableProfileGrid } from '@/components/workbench/VariableProfileGrid';
import { VersionHistoryPanel } from '@/components/workbench/VersionHistoryPanel';
import {
  checkServiceHealth,
  fetchCurrentUser,
  getStoredAccessToken,
  logoutAccount,
  type AuthUser,
} from '@/lib/auth-api';
import type {
  DatasetSession,
  DescriptiveAnalysisResult,
  StatisticalExecutionResponse,
} from '@/types/research';

type WorkbenchTab = 'explore' | 'prepare' | 'descriptive' | 'inferential' | 'export';

export default function ResearchWorkbenchPage() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authChecking, setAuthChecking] = useState(true);
  const [serviceReady, setServiceReady] = useState(true);

  const [session, setSession] = useState<DatasetSession | null>(null);
  const [activeTab, setActiveTab] = useState<WorkbenchTab>('explore');
  const [descriptiveResult, setDescriptiveResult] =
    useState<DescriptiveAnalysisResult | null>(null);
  const [inferentialResult, setInferentialResult] =
    useState<StatisticalExecutionResponse | null>(null);

  useEffect(() => {
    let active = true;

    async function hydrateSession() {
      const token = getStoredAccessToken();
      if (!token) {
        if (active) setAuthChecking(false);
        return;
      }
      try {
        const me = await fetchCurrentUser();
        if (active) setUser(me);
      } catch {
        if (active) setUser(null);
      } finally {
        if (active) setAuthChecking(false);
      }
    }

    hydrateSession();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    const poll = async () => {
      const ok = await checkServiceHealth();
      if (active) setServiceReady(ok);
    };
    poll();
    const timer = window.setInterval(poll, 30000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  async function handleSignOut() {
    await logoutAccount();
    setUser(null);
    setSession(null);
    setDescriptiveResult(null);
    setInferentialResult(null);
    setActiveTab('explore');
  }

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-600">
        Restoring your Statyra Research Agent workspace...
      </div>
    );
  }

  if (!user) {
    return <AuthGate onAuthenticated={(authedUser) => setUser(authedUser)} />;
  }

  const activeVersion =
    session?.version_history.find((v) => v.version_id === session.current_version_id) ??
    session?.version_history[session.version_history.length - 1] ??
    null;

  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-900 text-white">
              <Database className="h-4 w-4" />
            </div>
            <div>
              <h1 className="text-sm font-semibold tracking-tight text-slate-900 sm:text-base">
                Statyra Research Agent
              </h1>
              <p className="text-xs text-slate-500">
                Autonomous Data Research &amp; Econometric Analysis
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 text-xs">
            {session && (
              <>
                <span className="rounded-lg bg-slate-100 px-2.5 py-1 font-medium text-slate-800">
                  {session.dataset_title}
                </span>
                {activeVersion && (
                  <span
                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2.5 py-1 font-mono text-emerald-700"
                    title={`Verified version ${activeVersion.version_id}`}
                  >
                    <ShieldCheck className="h-3.5 w-3.5" />
                    {activeVersion.version_id}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setSession(null);
                    setDescriptiveResult(null);
                    setInferentialResult(null);
                    setActiveTab('explore');
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 font-medium text-slate-600 hover:bg-slate-100"
                >
                  Switch Dataset
                </button>
              </>
            )}

            <span className="hidden rounded-lg bg-slate-100 px-2.5 py-1 font-medium text-slate-700 sm:inline-block">
              {user.full_name || user.email}
            </span>

            <button
              type="button"
              onClick={handleSignOut}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-100"
            >
              <LogOut className="h-3.5 w-3.5" />
              Sign Out
            </button>
          </div>
        </div>

        {session && (
          <nav className="mx-auto flex max-w-7xl gap-1 overflow-x-auto px-4 sm:px-6">
            {(
              [
                { id: 'explore', label: 'Explore', fullTitle: 'Explore Data', icon: Layers },
                { id: 'prepare', label: 'Prepare', fullTitle: 'Data Preparation', icon: GitBranch },
                { id: 'descriptive', label: 'Descriptive', fullTitle: 'Descriptive Analysis', icon: BarChart3 },
                { id: 'inferential', label: 'Statistical', fullTitle: 'Statistical Analysis', icon: Sparkles },
                { id: 'export', label: 'Reports', fullTitle: 'Research Reports', icon: FileCheck2 },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              const isCurrent = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  title={tab.fullTitle}
                  onClick={() => setActiveTab(tab.id)}
                  className={`inline-flex items-center gap-1.5 border-b-2 px-3.5 py-2.5 text-xs font-medium whitespace-nowrap transition ${
                    isCurrent
                      ? 'border-indigo-600 text-indigo-600'
                      : 'border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {tab.label}
                </button>
              );
            })}
          </nav>
        )}
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6">
        {!serviceReady && (
          <div className="mb-5 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-800">
            The research service is temporarily unreachable. Please wait a moment and try again.
          </div>
        )}

        {!session ? (
          <SessionIngest
            onSessionLoaded={(loaded) => {
              setSession(loaded);
              setDescriptiveResult(null);
              setInferentialResult(null);
              setActiveTab('explore');
            }}
          />
        ) : activeTab === 'explore' ? (
          <div className="space-y-6">
            <div className="grid gap-4 sm:grid-cols-4">
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <p className="text-xs text-slate-500">Total Rows</p>
                <p className="mt-1 text-xl font-semibold text-slate-900">
                  {session.row_count.toLocaleString()}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <p className="text-xs text-slate-500">Total Columns</p>
                <p className="mt-1 text-xl font-semibold text-slate-900">
                  {session.column_count.toLocaleString()}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <p className="text-xs text-slate-500">Selected Variables</p>
                <p className="mt-1 text-xl font-semibold text-indigo-600">
                  {session.active_selection.selected_columns.length} vars
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <p className="text-xs text-slate-500">Version History</p>
                <p className="mt-1 text-xl font-semibold text-emerald-700">
                  {session.version_history.length}
                </p>
              </div>
            </div>

            <VariableProfileGrid session={session} onSessionUpdated={setSession} />

            <DataPreviewTable
              sessionId={session.session_id}
              versionKey={session.current_version_id}
              selectedColumns={session.active_selection.selected_columns}
            />
          </div>
        ) : activeTab === 'prepare' ? (
          <div className="grid gap-6 lg:grid-cols-3">
            <div className="lg:col-span-2">
              <CleaningStudio session={session} onSessionUpdated={setSession} />
            </div>
            <div className="lg:col-span-1">
              <VersionHistoryPanel session={session} onSessionUpdated={setSession} />
            </div>
          </div>
        ) : activeTab === 'descriptive' ? (
          <DescriptivePanel
            session={session}
            result={descriptiveResult}
            onResultGenerated={setDescriptiveResult}
          />
        ) : activeTab === 'inferential' ? (
          <InferentialPanel
            session={session}
            result={inferentialResult}
            onResultGenerated={setInferentialResult}
          />
        ) : (
          <ReportExportCenter
            session={session}
            descriptiveResult={descriptiveResult}
            inferentialResult={inferentialResult}
          />
        )}
      </main>

      <footer className="border-t border-slate-200 bg-white py-4 text-center text-xs text-slate-500">
        Statyra Research Agent &middot; Created by Dorathy Dominic
      </footer>
    </div>
  );
}