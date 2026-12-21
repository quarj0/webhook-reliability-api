"use client";

import React, { useMemo, useState } from "react";
import Link from "next/link";
import { ArrowLeft, ArrowRight, BarChart3, ShieldCheck } from "lucide-react";
import { DocsShell } from "@/components/docs-shell";
import { DocsFooter } from "@/components/docs-footer";

const BENCHMARK_REVISION = "910bb934c2b41364dbe20e6ad5bdf5b3207ec4a0";

interface ProjectMetric {
  id: string;
  label: string;
  rate: string;
  accepted: number;
  p50: number;
  p95: number;
  p99: number;
}

const CANDIDATE_RUN: ProjectMetric[] = [
  { id: "p1", label: "Project 1", rate: "100 req/s", accepted: 800, p50: 13.49, p95: 74.31, p99: 171.2 },
  { id: "p2", label: "Project 2", rate: "100 req/s", accepted: 800, p50: 13.06, p95: 74.24, p99: 183.56 },
  { id: "p3", label: "Project 3", rate: "100 req/s", accepted: 800, p50: 13.07, p95: 76.02, p99: 234.53 },
  { id: "p4", label: "Project 4", rate: "100 req/s", accepted: 800, p50: 13.24, p95: 71.08, p99: 113.36 },
  { id: "p5", label: "Project 5", rate: "100 req/s", accepted: 800, p50: 13.28, p95: 76.76, p99: 134.62 },
  { id: "p6", label: "Project 6", rate: "10 req/s", accepted: 80, p50: 12.19, p95: 41.31, p99: 118.91 },
  { id: "p7", label: "Project 7", rate: "10 req/s", accepted: 80, p50: 11.97, p95: 66.28, p99: 107.12 },
];

const VARIANCE_BANDS = [
  { label: "Latest candidate", p99Range: "107.12–234.53 ms", note: "4,160 / 4,160 accepted • 0 drops" },
  { label: "Earlier run A", p99Range: "379–483 ms", note: "Same loopback harness, prior revision" },
  { label: "Earlier run B", p99Range: "619–823 ms", note: "Same loopback harness, prior revision" },
] as const;

type MetricKey = "p50" | "p95" | "p99";

export default function PerformancePage() {
  const [metric, setMetric] = useState<MetricKey>("p99");
  const [showVariance, setShowVariance] = useState(true);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("p3");

  const maxVal = useMemo(() => {
    const peak = Math.max(...CANDIDATE_RUN.map((r) => r[metric]));
    return Math.ceil(peak / 25) * 25;
  }, [metric]);

  const activeProject =
    CANDIDATE_RUN.find((r) => r.id === selectedProjectId) ?? CANDIDATE_RUN[0];

  return (
    <DocsShell>
      <main id="main" className="max-w-5xl space-y-10">
        <header className="space-y-4">
          <Link
            href="/docs"
            className="inline-flex items-center gap-1.5 font-mono text-xs text-zinc-400 hover:text-zinc-100"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Developer documentation
          </Link>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-2">
              <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
                Benchmarks • Loopback Snapshot
              </span>
              <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
                Webhook intake performance
              </h1>
              <p className="max-w-2xl text-sm leading-relaxed text-zinc-400">
                Hookstride accepted and reconciled all{" "}
                <strong className="text-zinc-100">4,160</strong> synthetic requests at{" "}
                <strong className="text-zinc-100">520 req/s</strong> for eight seconds in an
                isolated CI loopback container—not a production SLA.
              </p>
            </div>
            <div className="rounded-xl border border-zinc-800 bg-[#111113] px-3.5 py-2.5 text-xs">
              <div className="font-mono text-[10px] uppercase text-zinc-500">Revision</div>
              <div className="mt-0.5 font-mono text-orange-300">
                {BENCHMARK_REVISION.slice(0, 12)}
              </div>
              <div className="mt-0.5 font-mono text-[10px] text-zinc-500">
                <time dateTime="2026-12-06">Dec 6, 2026</time>
              </div>
            </div>
          </div>
        </header>

        {/* KPI Strip */}
        <section className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Accepted / Sent</div>
            <div className="mt-1 font-mono text-2xl font-bold text-emerald-400">4,160 / 4,160</div>
            <p className="mt-1 text-[11px] text-zinc-500">0 throttled, 0 HTTP 503s, 0 drops</p>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Per-project p50</div>
            <div className="mt-1 font-mono text-2xl font-bold text-zinc-100">11.97–13.49 ms</div>
            <p className="mt-1 text-[11px] text-zinc-500">Unpooled nearest-rank</p>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Per-project p99</div>
            <div className="mt-1 font-mono text-2xl font-bold text-orange-300">107.12–234.53 ms</div>
            <p className="mt-1 text-[11px] text-zinc-500">Snapshot, not a tail promise</p>
          </div>
        </section>

        {/* Interactive Percentile Visualizer */}
        <section className="space-y-4 rounded-2xl border border-zinc-800 bg-[#111113] p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-orange-400" />
              <div>
                <h2 className="text-sm font-semibold text-zinc-100">
                  Per-project latency distribution
                </h2>
                <p className="text-xs text-zinc-400">
                  Click a project bar to inspect all three percentiles.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-lg border border-zinc-800 bg-[#09090b] p-0.5 font-mono text-[11px]">
                {(["p50", "p95", "p99"] as const).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setMetric(key)}
                    className={`rounded-md px-2.5 py-1 uppercase cursor-pointer ${
                      metric === key
                        ? "bg-orange-500 text-white"
                        : "text-zinc-400 hover:text-zinc-100"
                    }`}
                  >
                    {key}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => setShowVariance((v) => !v)}
                className={`rounded-lg border px-2.5 py-1.5 font-mono text-[11px] cursor-pointer ${
                  showVariance
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-300"
                    : "border-zinc-800 bg-[#09090b] text-zinc-400"
                }`}
              >
                {showVariance ? "Hide run variance" : "Show run variance"}
              </button>
            </div>
          </div>

          <div className="space-y-2.5 pt-2">
            {CANDIDATE_RUN.map((row) => {
              const value = row[metric];
              const pct = Math.min(100, Math.round((value / maxVal) * 100));
              const selected = row.id === selectedProjectId;
              return (
                <button
                  key={row.id}
                  type="button"
                  onClick={() => setSelectedProjectId(row.id)}
                  className={`block w-full rounded-xl border p-3 text-left transition-colors cursor-pointer ${
                    selected
                      ? "border-indigo-500/60 bg-[#141419]"
                      : "border-zinc-800/70 bg-[#09090b] hover:border-zinc-700"
                  }`}
                >
                  <div className="mb-1.5 flex items-center justify-between text-xs">
                    <span className="font-medium text-zinc-100">
                      {row.label}{" "}
                      <span className="ml-1.5 font-mono text-[10px] text-zinc-500">
                        ({row.rate} • {row.accepted} req)
                      </span>
                    </span>
                    <span className="font-mono text-orange-300">{value.toFixed(2)} ms</span>
                  </div>
                  <div className="h-2.5 w-full overflow-hidden rounded-full bg-zinc-900">
                    <div
                      className={`h-full rounded-full transition-all ${
                        metric === "p99"
                          ? "bg-indigo-500"
                          : metric === "p95"
                            ? "bg-sky-400"
                            : "bg-emerald-400"
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </button>
              );
            })}
          </div>

          <div className="grid grid-cols-3 gap-3 rounded-xl border border-zinc-800 bg-[#09090b] p-3.5 font-mono text-xs">
            <div>
              <div className="text-[10px] uppercase text-zinc-500">{activeProject.label} p50</div>
              <div className="mt-0.5 text-emerald-400">{activeProject.p50.toFixed(2)} ms</div>
            </div>
            <div>
              <div className="text-[10px] uppercase text-zinc-500">{activeProject.label} p95</div>
              <div className="mt-0.5 text-sky-400">{activeProject.p95.toFixed(2)} ms</div>
            </div>
            <div>
              <div className="text-[10px] uppercase text-zinc-500">{activeProject.label} p99</div>
              <div className="mt-0.5 text-orange-300">{activeProject.p99.toFixed(2)} ms</div>
            </div>
          </div>

          {showVariance && (
            <div className="grid grid-cols-1 gap-3 border-t border-zinc-800 pt-4 sm:grid-cols-3">
              {VARIANCE_BANDS.map((band) => (
                <div
                  key={band.label}
                  className="rounded-xl border border-zinc-800/80 bg-[#09090b] p-3.5"
                >
                  <div className="font-mono text-[10px] uppercase text-zinc-500">
                    {band.label}
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-zinc-100">
                    {band.p99Range}
                  </div>
                  <p className="mt-0.5 text-[11px] text-zinc-500">{band.note}</p>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Methodology & Limitations */}
        <section className="space-y-3 rounded-2xl border border-zinc-800 bg-[#111113] p-5">
          <h2 className="text-base font-semibold text-zinc-100">Method &amp; scope limits</h2>
          <ol className="list-decimal space-y-2 pl-5 text-xs leading-relaxed text-zinc-400">
            <li>
              Go 1.27.4 HTTP test server and generator inside a network-isolated Linux x86-64
              container against a fresh PostgreSQL 17 Alpine fixture (12 writer / 4 reader
              connections).
            </li>
            <li>
              Seven projects, one fixture destination per project, unique idempotency keys on{" "}
              <code className="font-mono text-orange-300">/api/v1/events/</code>, 128 workers,
              and a bounded 1,024-entry queue.
            </li>
            <li>
              Eight-second schedule independent of response times; reconciles first-pass HTTP 201
              receipts, usage, outbox, and event totals.
            </li>
          </ol>
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-800 bg-[#09090b] p-3.5 text-xs text-zinc-400">
            <span className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 shrink-0 text-amber-300" />
              Excludes outbound receiver delivery, public TLS, and edge proxy hops.
            </span>
            <div className="flex gap-4 font-mono">
              <Link href="/docs/reference" className="text-orange-400 hover:text-orange-300">
                API Reference
              </Link>
              <Link href="/compare" className="inline-flex items-center gap-1 text-emerald-400 hover:text-emerald-300">
                Compare <ArrowRight className="h-3 w-3" />
              </Link>
            </div>
          </div>
        </section>

        <DocsFooter />
      </main>
    </DocsShell>
  );
}