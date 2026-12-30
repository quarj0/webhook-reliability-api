"use client";

import { useState } from "react";
import { BarChart3 } from "lucide-react";

type BenchmarkRow = readonly [number, string, string, string];
const metrics = ["p50", "p95", "p99"] as const;

// Visualize exactly the historical table below; no network or live SLA data.
export function DocsBenchmarkChart({ results }: { results: readonly BenchmarkRow[] }) {
  const [metricIndex, setMetricIndex] = useState<1 | 2 | 3>(3);
  const [selected, setSelected] = useState(0);
  const maximum = Math.max(...results.map((row) => Number(row[metricIndex])));
  const project = results[selected];
  return (
    <section aria-labelledby="benchmark-chart-heading" className="my-5 space-y-4 rounded-2xl border border-zinc-800 bg-[#111113] p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 id="benchmark-chart-heading" className="flex items-center gap-2 font-semibold text-zinc-100">
          <BarChart3 className="h-4 w-4 text-orange-400" aria-hidden="true" /> Per-project latency distribution
        </h3>
        <div role="group" aria-label="Latency percentile" className="flex rounded-lg border border-zinc-800 bg-[#09090b] p-1 font-mono text-xs text-zinc-300">
          {metrics.map((metric, index) => {
            const column = (index + 1) as 1 | 2 | 3;
            return <button key={metric} type="button" aria-pressed={column === metricIndex} onClick={() => setMetricIndex(column)} className={`rounded px-3 py-1 ${column === metricIndex ? "bg-orange-500 text-white" : "hover:bg-zinc-800"}`}>{metric}</button>;
          })}
        </div>
      </div>
      <div className="space-y-2">
        {results.map((row, index) => {
          const value = Number(row[metricIndex]);
          const percent = maximum > 0 ? 100 * value / maximum : 0;
          return (
            <button key={index} type="button" aria-pressed={selected === index} onClick={() => setSelected(index)} className={`block w-full rounded-xl border p-3 text-left ${selected === index ? "border-indigo-500/60 bg-[#141419]" : "border-zinc-800 bg-[#09090b]"}`}>
              <span className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-100">
                <span>Project {index + 1} <span className="font-mono text-zinc-400">({row[0]} accepted)</span></span>
                <span className="font-mono text-orange-300">{value.toFixed(2)} ms</span>
              </span>
              <span className="block h-2 overflow-hidden rounded-full bg-zinc-700" aria-hidden="true"><span className="block h-full rounded-full bg-indigo-500" style={{ width: `${percent}%` }} /></span>
            </button>
          );
        })}
      </div>
      {project && <div className="grid grid-cols-3 gap-2 rounded-xl border border-zinc-800 bg-[#09090b] p-3 font-mono text-xs text-zinc-300" aria-live="polite">
        {metrics.map((metric, index) => <div key={metric}><div>Project {selected + 1} {metric}</div><strong className="text-orange-300">{project[index + 1]} ms</strong></div>)}
      </div>}
      <p className="text-xs text-zinc-400">Historical loopback candidate, not live measurements or a latency promise. Values match the full evidence table below.</p>
    </section>
  );
}
