'use client';

import React, { useState } from 'react';
import {
  BarChart3,
  CheckCircle2,
  Database,
  FileCheck2,
  GitBranch,
  Layers,
  LogOut,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { CleaningStudio } from '@/components/workbench/CleaningStudio';
import { DataPreviewTable } from '@/components/workbench/DataPreviewTable';
import { DescriptivePanel } from '@/components/workbench/DescriptivePanel';
import { InferentialPanel } from '@/components/workbench/InferentialPanel';
import { ReportExportCenter } from '@/components/workbench/ReportExportCenter';
import { SessionIngest } from '@/components/workbench/SessionIngest';
import { VariableProfileGrid } from '@/components/workbench/VariableProfileGrid';
import { VersionHistoryPanel } from '@/components/workbench/VersionHistoryPanel';
import type {
  DatasetSession,
  DescriptiveAnalysisResult,
  StatisticalExecutionResponse,
} from '@/types/research';

type WorkbenchTab = 'explore' | 'prepare' | 'descriptive' | 'inferential' | 'export';

export default function ResearchWorkbenchPage() {
  const [session, setSession] = useState<DatasetSession | null>(null);
  const [activeTab, setActiveTab] = useState<WorkbenchTab>('explore');
  const [descriptiveResult, setDescriptiveResult] =
    useState<DescriptiveAnalysisResult | null>(null);
  const [inferentialResult, setInferentialResult] =
    useState<StatisticalExecutionResponse | null>(null);

  const activeVersion =
    session?.version_history.find((v) => v.version_id === session.current_version_id) ??
    session?.version_history[session.version_history.length - 1] ??
    null;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Top Application Header */}
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-900 text-white">
              <Database className="h-4 w-4" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-semibold tracking-tight text-slate-900 sm:text-base">
                  Data Analysis & Research Agent
                </h1>
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-200">
                  <CheckCircle2 className="h-3 w-3" />
                  Online
                </span>
              </div>
              <p className="text-xs text-slate-500">
                Intelligent Data Analysis & Research Workbench
              </p>
            </div>
          </div>

          {session && (
            <div className="flex flex-wrap items-center gap-2.5 text-xs">
              <span className="rounded-lg bg-slate-100 px-2.5 py-1 font-medium text-slate-800">
                {session.dataset_title}
              </span>
              <span className="rounded-lg bg-indigo-50 px-2.5 py-1 font-mono text-indigo-700">
                {session.session_id}
              </span>
              {activeVersion && (
                <span
                  className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2.5 py-1 font-mono text-emerald-700"
                  title={`SHA-256: ${activeVersion.sha256_checksum}`}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  {activeVersion.version_id} ({activeVersion.sha256_checksum.slice(0, 8)}…)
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
                <LogOut className="h-3.5 w-3.5" />
                Switch Dataset
              </button>
            </div>
          )}
        </div>

        {/* Workspace Navigation Tabs */}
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

      {/* Main Content */}
      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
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
    </div>
  );
}
