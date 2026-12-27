'use client';

import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, BarChart2, Info } from 'lucide-react';
import type { PlotlyChartSpec } from '@/types/research';

interface PlotlyChartCardProps {
  spec: PlotlyChartSpec;
  height?: number;
}

export function PlotlyChartCard({ spec, height = 340 }: PlotlyChartCardProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [renderError, setRenderError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const target = containerRef.current;
    if (!target) return;

    setRenderError(null);

    import('plotly.js-dist-min')
      .then((mod) => {
        if (cancelled || !containerRef.current) return;
        const Plotly = mod.default ?? mod;
        const mergedLayout: Record<string, unknown> = {
          autosize: true,
          height,
          margin: { l: 52, r: 24, t: 36, b: 48 },
          paper_bgcolor: 'rgba(0,0,0,0)',
          plot_bgcolor: 'rgba(248,250,252,0.7)',
          font: { family: 'inherit', size: 11, color: '#334155' },
          ...(spec.layout ?? {}),
        };

        return Plotly.react(containerRef.current, spec.data, mergedLayout, {
          responsive: true,
          displaylogo: false,
          modeBarButtonsToRemove: ['lasso2d', 'select2d'],
        });
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setRenderError(
            err instanceof Error ? err.message : 'Unable to render Plotly visualization.'
          );
        }
      });

    return () => {
      cancelled = true;
      if (target) {
        import('plotly.js-dist-min')
          .then((mod) => {
            const Plotly = mod.default ?? mod;
            Plotly.purge(target);
          })
          .catch(() => {
            // Ignore cleanup errors on unmount
          });
      }
    };
  }, [spec, height]);

  return (
    <div className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
      <div className="mb-2 flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5">
            <BarChart2 className="h-3.5 w-3.5 text-indigo-600" />
            <h4 className="text-xs font-semibold text-slate-900">{spec.title}</h4>
          </div>
          {spec.subtitle && (
            <p className="mt-0.5 text-[11px] text-slate-500">{spec.subtitle}</p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
          <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-slate-600">
            {spec.chart_type}
          </span>
          {spec.downsampled && (
            <span
              className="inline-flex items-center gap-1 rounded bg-amber-50 px-2 py-0.5 font-medium text-amber-800 ring-1 ring-amber-200"
              title={`Plotted ${spec.plotted_point_count ?? '?'} of ${spec.original_point_count ?? '?'} points`}
            >
              <Info className="h-2.5 w-2.5" />
              Downsampled ({spec.plotted_point_count?.toLocaleString()}/
              {spec.original_point_count?.toLocaleString()})
            </span>
          )}
        </div>
      </div>

      {renderError ? (
        <div className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
          <span>{renderError}</span>
        </div>
      ) : (
        <div ref={containerRef} className="w-full overflow-hidden" style={{ minHeight: height }} />
      )}
    </div>
  );
}
