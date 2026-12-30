"use client";

import { useEffect, useState } from "react";
import styles from "./live-delivery-flow.module.css";

type StatusTone = "ok" | "warn" | "fail" | "pull";

interface DestStep {
  id: string;
  name: string;
  sub: string;
  badge: string;
  tone: StatusTone;
}

interface FlowFrame {
  activeSource: string;
  ticker: string;
  destinations: DestStep[];
}

const SOURCES = [
  { id: "shopify", name: "Shopify", event: "order.paid", category: "Commerce" },
  { id: "paystack", name: "Paystack", event: "charge.success", category: "Payments" },
  { id: "github", name: "GitHub", event: "push", category: "Developer" },
  { id: "api", name: "Your API", event: "invoice.sent", category: "Outbound" },
] as const;

const FRAMES: FlowFrame[] = [
  {
    activeSource: "shopify",
    ticker: "shopify/order.paid → verified HMAC → fanning out to 4 destinations",
    destinations: [
      { id: "billing", name: "Billing API", sub: "200 OK · 142ms", badge: "200", tone: "ok" },
      { id: "analytics", name: "Analytics Hook", sub: "503 unavailable · queued", badge: "503", tone: "warn" },
      { id: "orders", name: "Order Sync", sub: "500 error · retained", badge: "500", tone: "fail" },
      { id: "erp", name: "Internal ERP", sub: "polling stream ready", badge: "PULL", tone: "pull" },
    ],
  },
  {
    activeSource: "paystack",
    ticker: "analytics-hook → automatic retry 2/5 with backoff · order-sync auto-replaying",
    destinations: [
      { id: "billing", name: "Billing API", sub: "200 OK · signed", badge: "200", tone: "ok" },
      { id: "analytics", name: "Analytics Hook", sub: "retrying attempt 2/5", badge: "RETRY", tone: "warn" },
      { id: "orders", name: "Order Sync", sub: "auto-replay triggered", badge: "REPLAY", tone: "warn" },
      { id: "erp", name: "Internal ERP", sub: "cursor acked", badge: "PULL", tone: "pull" },
    ],
  },
  {
    activeSource: "github",
    ticker: "github/push → routed by JSON field · analytics-hook recovered with 200 OK",
    destinations: [
      { id: "billing", name: "Billing API", sub: "200 OK · 118ms", badge: "200", tone: "ok" },
      { id: "analytics", name: "Analytics Hook", sub: "200 OK · recovered", badge: "200", tone: "ok" },
      { id: "orders", name: "Order Sync", sub: "auto-replay in flight", badge: "REPLAY", tone: "warn" },
      { id: "erp", name: "Internal ERP", sub: "2 events fetched", badge: "PULL", tone: "pull" },
    ],
  },
  {
    activeSource: "api",
    ticker: "your-api/invoice.sent → all 4 example destinations healthy",
    destinations: [
      { id: "billing", name: "Billing API", sub: "200 OK · 104ms", badge: "200", tone: "ok" },
      { id: "analytics", name: "Analytics Hook", sub: "200 OK · 156ms", badge: "200", tone: "ok" },
      { id: "orders", name: "Order Sync", sub: "200 OK · auto-replayed", badge: "200", tone: "ok" },
      { id: "erp", name: "Internal ERP", sub: "stream caught up", badge: "PULL", tone: "pull" },
    ],
  },
];

function statusClass(tone: StatusTone) {
  if (tone === "warn") return styles.statusWarn;
  if (tone === "fail") return styles.statusFail;
  if (tone === "pull") return styles.statusPull;
  return styles.statusOk;
}

export function LiveDeliveryFlow() {
  const [frameIndex, setFrameIndex] = useState(0);

  useEffect(() => {
    const prefersReduced =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (prefersReduced) return;

    const timer = window.setInterval(() => {
      setFrameIndex((current) => (current + 1) % FRAMES.length);
    }, 2800);

    return () => window.clearInterval(timer);
  }, []);

  const frame = FRAMES[frameIndex];

  return (
    <div
      className={styles.flowCard}
      role="img"
      aria-label="Illustrative delivery flow showing example provider and API events, delivery attempts, eligible recovery, and provisioned polling streams"
    >
      <div className={styles.header}>
        <span className={styles.kicker}>Delivery flow demo</span>
        <span className={styles.liveBadge}>
          <span className={styles.liveDot} aria-hidden="true" />
          Eligible recovery
        </span>
      </div>

      <div className={styles.grid}>
        <div className={styles.column}>
          <span className={styles.colLabel}>Sources</span>
          {SOURCES.map((source) => {
            const active = frame.activeSource === source.id;
            return (
              <div
                key={source.id}
                className={`${styles.node} ${active ? styles.nodeActive : ""}`}
              >
                <div className={styles.nodeText}>
                  <strong>{source.name}</strong>
                  <span>{source.event}</span>
                </div>
                <span className={styles.catTag}>{source.category}</span>
              </div>
            );
          })}
        </div>

        <div className={styles.hub} aria-hidden="true">
          <div className={styles.hubMark}>
            Hookstride<span>.</span>
          </div>
          <div className={styles.hubSub}>
            Verify · Persist
            <br />
            Route · Recover
          </div>
        </div>

        <div className={styles.column}>
          <span className={styles.colLabel}>Destinations</span>
          {frame.destinations.map((dest) => (
            <div key={dest.id} className={styles.node}>
              <div className={styles.nodeText}>
                <strong>{dest.name}</strong>
                <span>{dest.sub}</span>
              </div>
              <span className={`${styles.statusPill} ${statusClass(dest.tone)}`}>
                {dest.badge}
              </span>
            </div>
          ))}
        </div>
      </div>

      <div className={styles.ticker}>
        <span className={styles.tickerText}>{frame.ticker}</span>
        <span>Illustrative sequence · availability varies</span>
      </div>
    </div>
  );
}
