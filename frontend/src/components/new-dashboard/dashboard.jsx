'use client';

import React, { useState, useEffect, useMemo, useCallback, useRef, createContext, useContext } from 'react';
import {
  Activity,
  Webhook,
  GitBranch,
  AlertTriangle,
  Key,
  Search,
  CheckCircle2,
  RefreshCw,
  Copy,
  Check,
  Eye,
  EyeOff,
  Plus,
  Play,
  Pause,
  Send,
  X,
  ArrowUpRight,
  ArrowDownRight,
  Download,
  Layers,
  CreditCard,
  Sparkles,
  Building2,
  FolderKanban,
  Trash2,
  ShieldAlert,
  RotateCcw,
  Bell,
  LifeBuoy,
  Radio,
  Terminal,
  Menu,
  UserCog,
  Mail,
  LogOut,
  ShieldCheck,
} from 'lucide-react';

// ============================================================================
// 1. MODULAR NEXT.JS API CLIENT (Target: src/lib/hookstride-client.ts)
// ============================================================================
// The supplied prototype defines the future contracts. No legacy endpoint is called.
import { hookstrideApi } from './preview-client';
import { useLiveInventory, LiveKeys, liveRequest, useLiveResources, liveEventRecord } from './live-dashboard-api';
import { ApiKeysSection } from './api-keys-section';
import { ConnectionsSection } from './connections-section';
import { RoutingPreview } from './routing-preview';
import { AlertChannels } from './alert-channels';
import { SupportTickets } from './support-tickets';
import { ResourceEditDialog } from './resource-edit-dialog';
import { buildTrafficSeries, summarizeDeliveries, relativeEventTime } from './delivery-telemetry';
import { canReplay, recoverPreviewEvents, replayEntitlements } from './replay-policy';

// ============================================================================
// 2. SEED DATA & PLAN ENTITLEMENT CONSTANTS
// ============================================================================
const INITIAL_USER_ACCOUNT = {
  id: 'usr_kwame_01',
  fullName: 'Kwame Mensah',
  email: 'kwame@acme-corp.io',
  pendingEmail: '',
  authProvider: 'Passwordless Email + Google OAuth',
  createdAt: '2026-08-14',
  activeSessions: [
    {
      id: 'sess_current',
      device: 'Chrome on macOS • Cape Coast, GH',
      ip: '154.160.24.18',
      lastActive: 'Active now',
      current: true,
    },
    {
      id: 'sess_cli_02',
      device: 'HookStride CLI v1.4 • Ubuntu',
      ip: '102.176.91.42',
      lastActive: '3h ago',
      current: false,
    },
  ],
};

const INITIAL_WORKSPACE = {
  id: 'ws_acme_01',
  name: 'Acme Payments Ltd',
  slug: 'acme-payments',
  dataPlaneStatus: 'Provisioned & Healthy',
  tenantIsolation: 'Strict Multi-Tenant Isolation',
};

const INITIAL_PROJECTS = [
  {
    id: 'proj_checkout_prod',
    name: 'Checkout Core',
    slug: 'checkout-core',
    environment: 'Production',
    engineProvisioned: true,
    syncedAt: '2m ago',
    eventsThisPeriod: 184200,
    destinationsCount: 3,
    sourcesCount: 4,
    activeKeysCount: 2,
  },
  {
    id: 'proj_billing_sync',
    name: 'Subscription Ledger',
    slug: 'subscription-ledger',
    environment: 'Production',
    engineProvisioned: true,
    syncedAt: '5m ago',
    eventsThisPeriod: 42150,
    destinationsCount: 2,
    sourcesCount: 2,
    activeKeysCount: 1,
  },
];

const INITIAL_ENDPOINTS = [
  {
    id: 'ep_01',
    name: 'Primary Order Fulfillment',
    url: 'https://api.acme-corp.io/webhooks/orders',
    status: 'Active',
    successRate: 99.98,
    avgLatency: 84,
    rateLimit: '120 req/s',
    concurrency: '4 / 16 permits',
    circuitState: 'Closed',
    queueDepth: 0,
    oldestPending: '0ms',
    secret: 'whsec_8f9a2b3c4d5e6f7a8b9c0d1e2f3a4b5c',
    events24h: 112400,
    lastDelivery: '12s ago',
    subscribedTypes: ['payment_intent.succeeded', 'charge.succeeded'],
    autoReplay: {
      enabled: true,
      mode: 'on-recovery', // 'on-recovery' | 'scheduled'
      maxAttempts: 5,
      windowHours: 24,
    },
  },
  {
    id: 'ep_02',
    name: 'Ledger & Payout Worker',
    url: 'https://ledger.internal.acme-corp.io/hooks/settlement',
    status: 'Active',
    successRate: 99.91,
    avgLatency: 118,
    rateLimit: '60 req/s',
    concurrency: '2 / 12 permits',
    circuitState: 'Closed',
    queueDepth: 2,
    oldestPending: '140ms',
    secret: 'whsec_1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d',
    events24h: 54300,
    lastDelivery: '34s ago',
    subscribedTypes: ['transfer.success', 'invoice.paid'],
    autoReplay: {
      enabled: false,
      mode: 'on-recovery',
      maxAttempts: 3,
      windowHours: 12,
    },
  },
  {
    id: 'ep_03',
    name: 'Transactional Email Relay',
    url: 'https://notify.acme-corp.io/v1/webhook-intake',
    status: 'Degraded',
    successRate: 96.4,
    avgLatency: 412,
    rateLimit: '25 req/s',
    concurrency: '1 / 4 permits',
    circuitState: 'Half-Open',
    queueDepth: 19,
    oldestPending: '42s',
    secret: 'whsec_9z8y7x6w5v4u3t2s1r0q9p8o7n6m5l4k',
    events24h: 17500,
    lastDelivery: '1m ago',
    subscribedTypes: ['email.delivered', 'email.bounced'],
    autoReplay: {
      enabled: true,
      mode: 'on-recovery',
      maxAttempts: 5,
      windowHours: 24,
    },
  },
];

const INITIAL_SOURCES = [
  {
    id: 'src_stripe_primary',
    name: 'Stripe Live Payments',
    provider: 'Stripe',
    ingestUrl: 'https://in.hookstride.example/src/src_stripe_primary',
    verification: 'Stripe-Signature (Raw HMAC-SHA256)',
    deduplication: true,
    accepted24h: 98420,
    connectedDestinations: 2,
    status: 'Active',
  },
  {
    id: 'src_paystack_ng',
    name: 'Paystack Checkout NG',
    provider: 'Paystack',
    ingestUrl: 'https://in.hookstride.example/src/src_paystack_ng',
    verification: 'x-paystack-signature (HMAC-SHA512)',
    deduplication: true,
    accepted24h: 51200,
    connectedDestinations: 2,
    status: 'Active',
  },
  {
    id: 'src_github_deploy',
    name: 'GitHub Release Events',
    provider: 'GitHub',
    ingestUrl: 'https://in.hookstride.example/src/src_github_deploy',
    verification: 'X-Hub-Signature-256',
    deduplication: true,
    accepted24h: 1840,
    connectedDestinations: 1,
    status: 'Active',
  },
  {
    id: 'src_resend_mail',
    name: 'Resend Engagement Webhooks',
    provider: 'Resend',
    ingestUrl: 'https://in.hookstride.example/src/src_resend_mail',
    verification: 'svix-signature (HMAC-SHA256)',
    deduplication: true,
    accepted24h: 32740,
    connectedDestinations: 1,
    status: 'Active',
  },
];

const INITIAL_CONNECTIONS = [
  {
    id: 'conn_01',
    sourceName: 'Stripe Live Payments',
    destinationName: 'Primary Order Fulfillment',
    eventFilter: 'payment_intent.*, charge.succeeded',
    contractMode: 'passthrough',
    forwarded24h: 94100,
  },
  {
    id: 'conn_02',
    sourceName: 'Paystack Checkout NG',
    destinationName: 'Ledger & Payout Worker',
    eventFilter: 'charge.success, transfer.*',
    contractMode: 'envelope',
    forwarded24h: 51200,
  },
  {
    id: 'conn_03',
    sourceName: 'Resend Engagement Webhooks',
    destinationName: 'Transactional Email Relay',
    eventFilter: 'email.*',
    contractMode: 'passthrough',
    forwarded24h: 32740,
  },
];

const INITIAL_ISSUES = [
  {
    id: 'iss_01',
    destinationName: 'Transactional Email Relay',
    status: 'Retrying',
    firstSeen: '14m ago',
    summary: 'Elevated HTTP 429 rate-limit responses; respecting Retry-After backoff.',
    muted: false,
  },
];

const INITIAL_EVENTS = [
  {
    id: 'evt_01J9X8A1B2C3D4E5',
    direction: 'Inbound -> Outbound',
    source: 'Stripe',
    eventType: 'invoice.paid',
    destinationId: 'ep_01',
    destinationName: 'Primary Order Fulfillment',
    destinationUrl: 'https://api.acme-corp.io/webhooks/orders',
    status: 'Delivered',
    httpCode: 200,
    latencyMs: 82,
    timing: { dnsMs: 4, tcpMs: 9, tlsMs: 14, receiverMs: 55 },
    signatureVerified: true,
    idempotencyKey: 'idem_inv_982104a',
    timestamp: '2026-12-15T19:18:10Z',
    relativeTime: '1m ago',
    attempts: [
      {
        attempt: 1,
        timestamp: '19:18:10',
        status: 200,
        durationMs: 82,
        note: 'OK — Receipt acknowledged by receiver',
      },
    ],
    headers: {
      'Content-Type': 'application/json',
      'X-HookStride-Event-Id': 'evt_01J9X8A1B2C3D4E5',
      'X-HookStride-Signature': 't=1734290290,v1=3e9a81f0b4d12c9e',
    },
    payload: {
      event: 'invoice.paid',
      customer: 'cus_R92mK01x',
      amount_paid: 1699,
      currency: 'usd',
    },
  },
  {
    id: 'evt_01J9X7F9E8D7C6B5',
    direction: 'Inbound -> Outbound',
    source: 'Paystack',
    eventType: 'charge.success',
    destinationId: 'ep_02',
    destinationName: 'Ledger & Payout Worker',
    destinationUrl: 'https://ledger.internal.acme-corp.io/hooks/settlement',
    status: 'Delivered',
    httpCode: 200,
    latencyMs: 114,
    timing: { dnsMs: 5, tcpMs: 11, tlsMs: 18, receiverMs: 80 },
    signatureVerified: true,
    idempotencyKey: 'idem_psk_441029z',
    timestamp: '2026-12-15T19:16:44Z',
    relativeTime: '3m ago',
    attempts: [
      {
        attempt: 1,
        timestamp: '19:16:44',
        status: 200,
        durationMs: 114,
        note: 'OK — Receipt acknowledged by receiver',
      },
    ],
    headers: {
      'Content-Type': 'application/json',
      'X-HookStride-Event-Id': 'evt_01J9X7F9E8D7C6B5',
    },
    payload: {
      event: 'charge.success',
      reference: 'PSK_99018273',
      amount: 450000,
      currency: 'NGN',
    },
  },
  {
    id: 'evt_01J9X6M5N4P3Q2R1',
    direction: 'Inbound -> Outbound',
    source: 'Resend',
    eventType: 'email.bounced',
    destinationId: 'ep_03',
    destinationName: 'Transactional Email Relay',
    destinationUrl: 'https://notify.acme-corp.io/v1/webhook-intake',
    status: 'Retrying',
    httpCode: 429,
    latencyMs: 390,
    timing: { dnsMs: 6, tcpMs: 12, tlsMs: 19, receiverMs: 353 },
    signatureVerified: true,
    idempotencyKey: 'idem_rsd_772190k',
    timestamp: '2026-12-15T19:12:05Z',
    relativeTime: '7m ago',
    attempts: [
      {
        attempt: 1,
        timestamp: '19:12:05',
        status: 429,
        durationMs: 390,
        note: 'HTTP 429 Too Many Requests — Scheduled retry in 2m',
      },
    ],
    headers: {
      'Content-Type': 'application/json',
      'X-HookStride-Event-Id': 'evt_01J9X6M5N4P3Q2R1',
    },
    payload: {
      event: 'email.bounced',
      recipient: 'billing@customer.org',
      reason: 'mailbox_full',
    },
  },
  {
    id: 'evt_01J9X5K2L9M8N7B6',
    direction: 'Inbound -> Outbound',
    source: 'Stripe',
    eventType: 'payment_intent.payment_failed',
    destinationId: 'ep_01',
    destinationName: 'Primary Order Fulfillment',
    destinationUrl: 'https://api.acme-corp.io/webhooks/orders',
    status: 'Failed / DLQ',
    httpCode: 503,
    latencyMs: 520,
    timing: { dnsMs: 4, tcpMs: 10, tlsMs: 16, receiverMs: 490 },
    signatureVerified: true,
    idempotencyKey: 'idem_pi_551290x',
    timestamp: '2026-12-15T18:55:19Z',
    relativeTime: '24m ago',
    attempts: [
      {
        attempt: 1,
        timestamp: '18:55:19',
        status: 503,
        durationMs: 520,
        note: 'HTTP 503 Service Unavailable — Upstream maintenance window',
      },
    ],
    headers: {
      'Content-Type': 'application/json',
      'X-HookStride-Event-Id': 'evt_01J9X5K2L9M8N7B6',
    },
    payload: {
      event: 'payment_intent.payment_failed',
      customer: 'cus_R92mK01x',
      error: 'card_declined',
    },
  },
];

const TRAFFIC_WINDOWS = {
  '1h': [
    { label: '10m', delivered: 3100, retried: 18, failed: 2 },
    { label: '20m', delivered: 3420, retried: 12, failed: 1 },
    { label: '30m', delivered: 2980, retried: 24, failed: 3 },
    { label: '40m', delivered: 3650, retried: 9, failed: 0 },
    { label: '50m', delivered: 3890, retried: 15, failed: 1 },
    { label: 'Now', delivered: 4120, retried: 11, failed: 1 },
  ],
  '24h': [
    { label: '00:00', delivered: 24200, retried: 140, failed: 12 },
    { label: '04:00', delivered: 19800, retried: 95, failed: 6 },
    { label: '08:00', delivered: 31400, retried: 210, failed: 18 },
    { label: '12:00', delivered: 38900, retried: 185, failed: 9 },
    { label: '16:00', delivered: 36500, retried: 160, failed: 11 },
    { label: '20:00', delivered: 33400, retried: 130, failed: 7 },
  ],
  '7d': [
    { label: 'Mon', delivered: 172000, retried: 890, failed: 42 },
    { label: 'Tue', delivered: 181500, retried: 760, failed: 31 },
    { label: 'Wed', delivered: 194000, retried: 920, failed: 48 },
    { label: 'Thu', delivered: 188200, retried: 680, failed: 24 },
    { label: 'Fri', delivered: 205400, retried: 810, failed: 36 },
    { label: 'Sat', delivered: 142000, retried: 420, failed: 15 },
    { label: 'Sun', delivered: 151800, retried: 490, failed: 19 },
  ],
  '30d': [
    { label: 'Wk 1', delivered: 1120000, retried: 4800, failed: 210 },
    { label: 'Wk 2', delivered: 1240000, retried: 5100, failed: 195 },
    { label: 'Wk 3', delivered: 1310000, retried: 4300, failed: 160 },
    { label: 'Wk 4', delivered: 1395000, retried: 4600, failed: 174 },
  ],
};

// Flex unit rate: $2.99 per 25,000 credits ($0.1196 per 1,000 credits)
const FLEX_UNIT_CREDITS = 25000;
const FLEX_UNIT_PRICE = 2.99;
const FLEX_PRESET_AMOUNTS = [25000, 50000, 100000, 250000];

const PLAN_TIERS = [
  {
    id: 'free',
    name: 'Free',
    price: '$0',
    period: '/ month',
    allowanceLabel: '50,000 events / month',
    quotaLimit: 50000,
    historyDays: 7,
    projectLimit: 1,
    destinationLimit: 3,
    features: [
      '50,000 monthly accepted events',
      '7-day searchable event history',
      '1 project & up to 3 destinations',
      'Manual replay',
    ],
  },
  {
    id: 'flex',
    name: 'Flex',
    price: 'From $2.99',
    period: 'prepaid credits of choice',
    allowanceLabel: '25,000+ non-expiring credits',
    quotaLimit: 25000,
    historyDays: 30,
    projectLimit: 3,
    destinationLimit: 10,
    features: [
      'Choose any credit amount (25k – 1M+)',
      'Non-expiring prepaid credit balance',
      'Zero postpaid overage fees',
      '3 projects & up to 10 destinations',
    ],
  },
  {
    id: 'team',
    name: 'Team',
    price: '$16.99',
    period: '/ 30 days',
    allowanceLabel: '250,000 events / 30 days',
    quotaLimit: 250000,
    historyDays: 90,
    projectLimit: 10,
    destinationLimit: 25,
    features: [
      '250,000 events per 30-day period',
      '90-day event history & exports',
      '10 projects & up to 25 destinations',
      'Team RBAC, Slack & custom webhook alerts',
    ],
  },
];

const INITIAL_TEAM = [
  {
    id: 'mem_01',
    name: 'Kwame Mensah',
    email: 'kwame@acme-corp.io',
    role: 'Owner',
    mfaEnabled: true,
    projectAccess: 'All Projects',
    status: 'Active',
  },
  {
    id: 'mem_02',
    name: 'Ama Boateng',
    email: 'ama@acme-corp.io',
    role: 'Admin',
    mfaEnabled: true,
    projectAccess: 'All Projects',
    status: 'Active',
  },
];

const INITIAL_API_KEYS = [
  {
    id: 'key_01',
    name: 'Checkout Service Live',
    prefix: 'hsk_live_99a1...4f2c',
    scope: 'events:write, events:read',
    project: 'Checkout Core',
    expiresAt: '2027-06-30',
    lastUsed: '4s ago',
    status: 'Active',
  },
  {
    id: 'key_02',
    name: 'CI Replay Automation',
    prefix: 'hsk_live_31b8...9e0d',
    scope: 'events:read, events:replay',
    project: 'Checkout Core',
    expiresAt: '2027-03-15',
    lastUsed: '2h ago',
    status: 'Active',
  },
];

const INITIAL_BILLING_RECORDS = [
  {
    id: 'bill_01',
    date: '2026-12-01',
    description: 'Team Plan — 30-Day Subscription (250,000 events)',
    reference: 'PSK_REF_90817263',
    amount: '$16.99',
    status: 'Active',
  },
  {
    id: 'bill_02',
    date: '2026-11-01',
    description: 'Team Plan — 30-Day Subscription (250,000 events)',
    reference: 'PSK_REF_80192837',
    amount: '$16.99',
    status: 'Delivered',
  },
];

// ============================================================================
// 3. SHARED REUSABLE UI PRIMITIVES & SIDEBAR
// ============================================================================
export function StatusPill({ status }) {
  const styles = {
    Active: 'bg-emerald-500/12 text-emerald-300 border-emerald-500/25',
    Delivered: 'bg-emerald-500/12 text-emerald-300 border-emerald-500/25',
    Closed: 'bg-emerald-500/12 text-emerald-300 border-emerald-500/25',
    Verified: 'bg-emerald-500/12 text-emerald-300 border-emerald-500/25',
    'Auto-Replay ON': 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30',
    'Manual Only': 'bg-zinc-800/90 text-zinc-400 border-zinc-700',
    Retrying: 'bg-amber-500/12 text-amber-300 border-amber-500/25',
    Degraded: 'bg-amber-500/12 text-amber-300 border-amber-500/25',
    'Half-Open': 'bg-amber-500/12 text-amber-300 border-amber-500/25',
    'Pending Invite': 'bg-amber-500/12 text-amber-300 border-amber-500/25',
    'Pending Verification': 'bg-amber-500/12 text-amber-300 border-amber-500/25',
    'Failed / DLQ': 'bg-rose-500/12 text-rose-300 border-rose-500/25',
    Open: 'bg-rose-500/12 text-rose-300 border-rose-500/25',
    Paused: 'bg-zinc-800 text-zinc-400 border-zinc-700',
  };
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-mono border ${
        styles[status] || 'bg-zinc-800 text-zinc-300 border-zinc-700'
      }`}
    >
      {status}
    </span>
  );
}

export function HighlightText({ text, query }) {
  const str = String(text ?? '');
  if (!query || !query.trim()) return <>{str}</>;
  const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const parts = str.split(new RegExp(`(${escaped})`, 'gi'));
  return (
    <>
      {parts.map((part, i) =>
        part.toLowerCase() === query.toLowerCase() ? (
          <mark key={i} className="bg-indigo-500/35 text-indigo-100 rounded px-0.5">
            {part}
          </mark>
        ) : (
          part
        )
      )}
    </>
  );
}

export function FeaturePendingNotice({
  title,
  endpointContract,
  description,
  onProbeEndpoint,
  probing,
}) {
  return (
    <div className="p-4 rounded-xl bg-[#111113] border border-indigo-500/30 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div className="space-y-1 text-xs">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-mono text-[10px] uppercase">
            Awaiting Backend Endpoint
          </span>
          <span className="font-semibold text-zinc-100">{title}</span>
        </div>
        <p className="text-zinc-400 leading-relaxed">{description}</p>
        <p className="font-mono text-[11px] text-zinc-500">Target Contract: {endpointContract}</p>
      </div>
      <button
        type="button"
        onClick={onProbeEndpoint}
        disabled={probing}
        className="shrink-0 px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-mono text-zinc-200 cursor-pointer"
      >
        {probing ? 'Probing...' : 'Test API Readiness'}
      </button>
    </div>
  );
}

export function DashboardSidebar({
  currentPlan,
  effectiveQuotaLimit,
  accountUsage,
  projects,
  activeProjectId,
  onSelectProject,
  activeEnvironment,
  onSelectEnvironment,
  navSections,
  activeNav,
  onSelectNav,
  mobileOpen,
  onCloseMobile,
  userAccount,
  live = false,
  allowance,
}) {
  const activeProj = projects.find((p) => p.id === activeProjectId) || projects[0] || null;
  const quotaCap = effectiveQuotaLimit;
  const isFlex = currentPlan.id === 'flex';
  const usagePct = live && (!allowance||typeof allowance.events_used!=='number') ? 0 : quotaCap > 0 ? Math.min(100, Math.round(accountUsage / quotaCap * 100)) : (accountUsage > 0 ? 100 : 0);

  const sidebarContent = (
    <aside className="w-64 h-full bg-[#0c0c0e] border-r border-zinc-800/90 flex flex-col justify-between overflow-hidden">
      <div className="p-4 border-b border-zinc-800/90 space-y-3 shrink-0">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center font-mono font-bold text-xs text-white">
              HS
            </div>
            <div>
              <span className="font-semibold text-sm tracking-tight text-zinc-100 block leading-none">
                HookStride
              </span>
              <span className="text-[10px] font-mono text-zinc-500">Webhook Infrastructure</span>
            </div>
          </div>
          <button
            type="button"
            onClick={onCloseMobile}
            className="lg:hidden p-1.5 rounded-lg text-zinc-400 hover:text-zinc-200 hover:bg-zinc-900 cursor-pointer"
            aria-label="Close navigation menu"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Environment Switcher (Production vs Testing) */}
        <div className="space-y-1">
          <span className="text-[10px] font-mono uppercase text-zinc-500 block">Environment</span>
          <div className="grid grid-cols-2 gap-1 p-1 rounded-lg bg-[#09090b] border border-zinc-800">
            {['Production', 'Testing'].map((env) => {
              const selected = activeEnvironment === env;
              return (
                <button
                  key={env}
                  type="button"
                  onClick={() => onSelectEnvironment(env)}
                  className={`py-1.5 px-2 rounded-md text-[11px] font-mono transition-colors cursor-pointer flex items-center justify-center gap-1.5 ${
                    selected
                      ? env === 'Production'
                        ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                        : 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
                      : 'text-zinc-500 hover:text-zinc-300'
                  }`}
                >
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      env === 'Production' ? 'bg-emerald-400' : 'bg-amber-400'
                    }`}
                  />
                  {env}
                </button>
              );
            })}
          </div>
        </div>

        {/* Active Project Selector */}
        <div className="space-y-1">
          <label className="text-[10px] font-mono uppercase text-zinc-500 block">
            Active Project
          </label>
          {projects.length > 0 ? (
            <select
              value={activeProjectId}
              onChange={(e) => onSelectProject(e.target.value)}
              className="w-full bg-[#111113] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-100 focus:outline-none focus:border-indigo-500/60 cursor-pointer"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          ) : (
            <button
              type="button"
              onClick={() => {
                onSelectNav('projects');
                onCloseMobile();
              }}
              className="w-full bg-[#111113] hover:bg-zinc-900 border border-dashed border-zinc-700 rounded-lg px-2.5 py-1.5 text-xs text-indigo-300 text-left flex items-center justify-between cursor-pointer"
            >
              <span>No projects yet</span>
              <span className="font-mono text-[10px]">+ Create</span>
            </button>
          )}
        </div>
      </div>

      {/* Independently Scrollable Navigation List */}
      <nav className="flex-1 overflow-y-auto overscroll-contain p-3 space-y-5">
        {navSections.map((sec) => (
          <div key={sec.label} className="space-y-1">
            <div className="px-2.5 text-[10px] font-mono uppercase tracking-wider text-zinc-500">
              {sec.label}
            </div>
            {sec.items.map((item) => {
              const Icon = item.icon;
              const isActive = activeNav === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    onSelectNav(item.id);
                    onCloseMobile();
                  }}
                  className={`w-full flex items-center justify-between px-2.5 py-2 rounded-lg text-xs transition-colors cursor-pointer ${
                    isActive
                      ? 'bg-indigo-600/15 text-indigo-200 border border-indigo-500/30 font-medium'
                      : 'text-zinc-400 hover:text-zinc-100 hover:bg-zinc-900/70'
                  }`}
                >
                  <span className="flex items-center gap-2.5 truncate">
                    <Icon
                      className={`w-3.5 h-3.5 shrink-0 ${
                        isActive ? 'text-indigo-400' : 'text-zinc-500'
                      }`}
                    />
                    <span className="truncate">{item.label}</span>
                  </span>
                  {item.badge != null && (
                    <span className="px-1.5 py-0.2 rounded bg-zinc-900 border border-zinc-800 font-mono text-[10px] text-zinc-400">
                      {item.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      {/* Account Pill + Workspace Quota Footer */}
      <div className="p-3.5 border-t border-zinc-800/90 bg-[#09090b] space-y-3 shrink-0">
        <button
          type="button"
          onClick={() => {
            onSelectNav('account');
            onCloseMobile();
          }}
          className="w-full p-2 rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800/90 flex items-center gap-2.5 text-left transition-colors cursor-pointer"
        >
          <div className="w-7 h-7 rounded-full bg-indigo-600/25 border border-indigo-500/40 flex items-center justify-center font-mono text-[11px] font-semibold text-indigo-200 shrink-0">
            {userAccount.fullName
              .split(' ')
              .map((n) => n[0])
              .join('')
              .slice(0, 2)
              .toUpperCase()}
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-xs font-medium text-zinc-100 truncate">
              {userAccount.fullName}
            </div>
            <div className="text-[10px] font-mono text-zinc-500 truncate">{userAccount.email}</div>
          </div>
        </button>

        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-[11px]">
            <span className="font-medium text-zinc-300">{isFlex ? 'Flex credits remaining' : currentPlan.name + ' Allowance'}</span>
            <span className="font-mono text-zinc-400">{live && (!allowance || (!isFlex && typeof allowance.events_used!=='number'))?'—':isFlex ? quotaCap.toLocaleString() : `${usagePct}%`}</span>
          </div>
          <div className="w-full h-1.5 rounded-full bg-zinc-800 overflow-hidden">
            <div className="h-full bg-indigo-500 rounded-full" style={{ width: `${isFlex ? (quotaCap > 0 ? 100 : 0) : usagePct}%` }} />
          </div>
          <div className="flex items-center justify-between text-[10px] font-mono text-zinc-500">
            <span data-testid="account-usage">{live&&typeof allowance?.events_used!=='number'?'—':accountUsage.toLocaleString()} used</span>
            {!isFlex && <span>{live&&typeof allowance?.event_quota!=='number'?'—':quotaCap.toLocaleString()}</span>}
          </div>
        </div>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden lg:block lg:h-screen lg:sticky lg:top-0 shrink-0">
        {sidebarContent}
      </div>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div className="fixed inset-0 bg-black/75 backdrop-blur-xs" onClick={onCloseMobile} />
          <div className="relative z-10 h-full">{sidebarContent}</div>
        </div>
      )}
    </>
  );
}

// ============================================================================
// 4. MODULAR OVERVIEW SECTION (Target: src/components/delivery-overview.tsx)
// ============================================================================
export function DeliveryOverviewSection({
  dlqEvents,
  timeWindow,
  setTimeWindow,
  trafficSeries,
  maxTrafficVal,
  endpoints,
  events,
  liveStreamActive,
  setLiveStreamActive,
  copiedId,
  onCopySecret,
  onToggleEndpoint,
  onOpenAddDestModal,
  onSelectEvent,
  onNavigate,
  isSandboxEnv,
  liveMetrics,
  canCreateDestination = true,
  canEditDestination = true,
}) {
  const summary = summarizeDeliveries(events, Date.now(), '24h');
  const totalAccepted = summary.accepted.toLocaleString();
  const successRateDisplay = summary.accepted ? `${summary.successRate.toFixed(2)}%` : '—';
  const p95Display = summary.p95 === null ? '—' : `${summary.p95}ms`;

  const kpis = [
    {
      label: 'Total Accepted (24h)',
      value: totalAccepted,
      delta: summary.accepted ? 'Recorded' : 'No traffic',
      positive: isSandboxEnv || events.length > 0,
      sub: 'Transactional durable intake',
    },
    {
      label: 'Delivery Success Rate',
      value: successRateDisplay,
      delta: summary.accepted ? 'Recorded' : 'Idle',
      positive: true,
      sub: 'Delivered events in the last 24h',
    },
    {
      label: 'End-to-End Latency (p95)',
      value: p95Display,
      delta: summary.accepted ? 'Measured' : 'Idle',
      positive: true,
      sub: 'Recorded delivery latency (24h)',
    },
    {
      label: 'Retrying / DLQ Queue',
      value: `${dlqEvents.length}`,
      delta: dlqEvents.length > 0 ? 'Attention' : 'Clear',
      positive: dlqEvents.length === 0,
      sub: 'Auto-replay or manual recovery',
    },
  ];

  if(liveMetrics!==undefined){const actual=liveMetrics?.events;const display=v=>typeof v==='number'?v.toLocaleString():'—';kpis[0]={...kpis[0],value:display(actual?.total),delta:'',positive:false};kpis[1]={...kpis[1],value:typeof actual?.terminal_success_rate==='number'?actual.terminal_success_rate.toFixed(2)+'%':'—',delta:'',positive:false};kpis[2]={...kpis[2],value:'—',delta:'',positive:false};kpis[3]={...kpis[3],value:'—',delta:'',positive:false};}
  return (
    <div className="space-y-6">

      {/* 4 KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        {kpis.map((kpi) => (
          <div
            key={kpi.label}
            className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2"
          >
            <div className="flex items-center justify-between text-xs text-zinc-400">
              <span>{kpi.label}</span>
              <span
                className={`inline-flex items-center gap-0.5 font-mono text-[11px] ${
                  kpi.positive ? 'text-emerald-400' : 'text-amber-300'
                }`}
              >
                {kpi.positive ? (
                  <ArrowUpRight className="w-3 h-3" />
                ) : (
                  <ArrowDownRight className="w-3 h-3" />
                )}
                {kpi.delta}
              </span>
            </div>
            <div className="text-2xl font-bold font-mono tracking-tight text-zinc-100">
              {kpi.value}
            </div>
            <p className="text-[11px] text-zinc-500">{kpi.sub}</p>
          </div>
        ))}
      </div>

      {/* Traffic & Outcome Stacked Bar Chart + Live Stream */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col justify-between space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-zinc-100">
                Delivery Throughput & Retry Outcomes
              </h2>
              <p className="text-xs text-zinc-400 mt-0.5">
                Stacked delivery status across active destinations
              </p>
            </div>
            <div className="flex items-center gap-1 bg-[#09090b] p-1 rounded-lg border border-zinc-800">
              {['1h', '24h', '7d', '30d'].map((win) => (
                <button
                  key={win}
                  type="button"
                  disabled={liveMetrics!==undefined&&win!=='24h'}
                  onClick={() => setTimeWindow(win)}
                  className={`px-2.5 py-1 rounded text-xs font-mono cursor-pointer ${
                    timeWindow === win
                      ? 'bg-indigo-600 text-white'
                      : 'text-zinc-400 hover:text-zinc-200'
                  }`}
                >
                  {win}
                </button>
              ))}
            </div>
          </div>

          <div className="h-48 flex items-end gap-3 pt-4 px-2">
            {trafficSeries.map((pt) => {
              const totalPt = pt.delivered + pt.retried + pt.failed;
              const delH =
                totalPt === 0 ? 3 : pt.delivered === 0 ? 0 : Math.max(2, Math.round((pt.delivered / maxTrafficVal) * 150));
              const retH =
                pt.retried === 0 ? 0 : Math.max(2, Math.round((pt.retried / maxTrafficVal) * 150));
              const failH =
                pt.failed === 0 ? 0 : Math.max(1, Math.round((pt.failed / maxTrafficVal) * 150));
              return (
                <div key={pt.label} className="flex-1 flex flex-col items-center gap-2">
                  <div className="w-full max-w-[44px] flex flex-col-reverse rounded-t overflow-hidden">
                    <div
                      style={{ height: `${delH}px` }}
                      className={
                        totalPt === 0
                          ? 'bg-zinc-800/80'
                          : 'bg-emerald-500/80 hover:bg-emerald-400 transition-all'
                      }
                      title={`Delivered: ${pt.delivered.toLocaleString()}`}
                    />
                    {retH > 0 && (
                      <div
                        style={{ height: `${retH}px` }}
                        className="bg-amber-400/85"
                        title={`Retried: ${pt.retried.toLocaleString()}`}
                      />
                    )}
                    {failH > 0 && (
                      <div
                        style={{ height: `${failH}px` }}
                        className="bg-rose-500/90"
                        title={`Failed: ${pt.failed.toLocaleString()}`}
                      />
                    )}
                  </div>
                  <span className="text-[11px] font-mono text-zinc-500">{pt.label}</span>
                </div>
              );
            })}
          </div>

          <div className="flex items-center justify-between pt-2 border-t border-zinc-800/80 text-[11px] text-zinc-400">
            <div className="flex items-center gap-4">
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-emerald-500" /> Delivered
              </span>
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-amber-400" /> Retried
              </span>
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-rose-500" /> Failed / DLQ
              </span>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('logs')}
              className="text-indigo-400 hover:text-indigo-300 font-mono cursor-pointer"
            >
              Open Delivery Inspector →
            </button>
          </div>
        </div>

        {/* Real-Time Incoming Event Stream */}
        <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col justify-between space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span
                className={`w-2 h-2 rounded-full ${
                  liveStreamActive ? 'bg-emerald-400 animate-ping' : 'bg-zinc-600'
                }`}
              />
              <h2 className="text-sm font-semibold text-zinc-100">Live Event Stream</h2>
            </div>
            <button
              type="button"
              disabled={liveMetrics!==undefined}
              onClick={() => setLiveStreamActive((v) => !v)}
              className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-[11px] font-mono text-zinc-300 cursor-pointer"
            >
              {liveStreamActive ? 'Pause' : 'Resume'}
            </button>
          </div>

          <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
            {events.slice(0, 6).map((ev) => (
              <button
                key={ev.id}
                type="button"
                onClick={() => onSelectEvent(ev.id)}
                className="w-full text-left p-2.5 rounded-lg bg-[#09090b] hover:bg-zinc-900/90 border border-zinc-800/90 transition-colors cursor-pointer"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] text-indigo-300 truncate">
                    {ev.eventType}
                  </span>
                  <span className="font-mono text-[10px] text-zinc-500 shrink-0">
                    {ev.relativeTime}
                  </span>
                </div>
                <div className="flex items-center justify-between mt-1 text-[11px]">
                  <span className="text-zinc-400 truncate">{ev.destinationName}</span>
                  <span
                    className={`font-mono ${
                      ev.httpCode < 300 ? 'text-emerald-400' : 'text-amber-300'
                    }`}
                  >
                    {ev.httpCode} • {ev.latencyMs}ms
                  </span>
                </div>
              </button>
            ))}
            {events.length === 0 && (
              <div className="py-10 px-4 text-center rounded-lg bg-[#09090b] border border-dashed border-zinc-800 space-y-1.5">
                <p className="text-xs font-medium text-zinc-300">No production events received yet</p>
                <p className="text-[11px] text-zinc-500">
                  Ingest a live webhook or switch to Testing mode to inspect simulated traffic.
                </p>
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={() => onNavigate('test-studio')}
            className="w-full py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-xs text-zinc-300 cursor-pointer"
          >
            Dispatch Synthetic Event
          </button>
        </div>
      </div>

      {/* Configured Destination Endpoints Table */}
      <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
        <div className="p-4 border-b border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100">Configured Destination Endpoints</h2>
            <p className="text-xs text-zinc-400 mt-0.5">
              Real-time delivery health, auto-replay mode, and HMAC signing credentials
            </p>
          </div>
          <button
            type="button"
            disabled={!canCreateDestination}
            onClick={onOpenAddDestModal}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            Add Destination
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                <th className="py-2.5 px-4">Endpoint</th>
                <th className="py-2.5 px-4">Status & Recovery</th>
                <th className="py-2.5 px-4">Success / Latency</th>
                <th className="py-2.5 px-4">Signing Secret</th>
                <th className="py-2.5 px-4 text-right">Controls</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70 text-xs">
              {endpoints.map((ep) => (
                <tr key={ep.id} className="hover:bg-zinc-900/50">
                  <td className="py-3 px-4">
                    <div className="font-medium text-zinc-100">{ep.name}</div>
                    <div className="font-mono text-[11px] text-zinc-500 truncate max-w-xs">
                      {ep.url}
                    </div>
                  </td>
                  <td className="py-3 px-4">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <StatusPill status={ep.status} />
                      <StatusPill
                        status={ep.autoReplay?.enabled ? 'Auto-Replay ON' : 'Manual Only'}
                      />
                    </div>
                  </td>
                  <td className="py-3 px-4 font-mono text-zinc-300">
                    {ep.successRate}% • {ep.avgLatency}ms
                  </td>
                  <td className="py-3 px-4 font-mono text-[11px] text-zinc-400">
                    <div className="flex items-center gap-2">
                      <span>{ep.secret.slice(0, 12)}...</span>
                      <button
                        type="button"
                        disabled={liveMetrics!==undefined&&!ep.secret}
                        onClick={() => onCopySecret(ep.secret, ep.id)}
                        className="text-zinc-400 hover:text-zinc-200 cursor-pointer"
                        title="Copy Signing Secret"
                      >
                        {copiedId === ep.id ? (
                          <Check className="w-3.5 h-3.5 text-emerald-400" />
                        ) : (
                          <Copy className="w-3.5 h-3.5" />
                        )}
                      </button>
                    </div>
                  </td>
                  <td className="py-3 px-4 text-right">
                    <button
                      type="button"
                      disabled={!canEditDestination}
                      onClick={() => onToggleEndpoint(ep.id)}
                      className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-[11px] text-zinc-200 cursor-pointer"
                    >
                      {ep.status === 'Paused' ? 'Resume' : 'Pause'}
                    </button>
                  </td>
                </tr>
              ))}
              {endpoints.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-zinc-500">
                    No destination endpoints registered in this environment yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// 5. MODULAR SEARCHABLE LOGS SECTION (Target: src/components/activity-results.tsx)
// ============================================================================
export function SearchableLogsSection({
  logQuery,
  setLogQuery,
  logSearchScope,
  setLogSearchScope,
  logStatusFilter,
  setLogStatusFilter,
  logHttpClassFilter,
  setLogHttpClassFilter,
  logSourceFilter,
  setLogSourceFilter,
  logDestinationFilter,
  setLogDestinationFilter,
  endpoints,
  filteredEvents,
  totalEventsCount,
  historyDays,
  onExportLogs,
  onSelectEvent,
  onReplayEvent,
  live = false,
}) {
  return (
    <div className="space-y-4">
      <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
        <div className="flex flex-col md:flex-row gap-2.5">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-zinc-500 absolute left-3.5 top-2.5" />
            <input
              type="text"
              value={logQuery}
              onChange={(e) => setLogQuery(e.target.value)}
              placeholder="Query event IDs (evt_...), payload JSON values (cus_R92mK01x, NGN), headers, or receiver errors..."
              className="w-full bg-[#09090b] border border-zinc-800 rounded-lg pl-10 pr-20 py-2 text-xs text-zinc-100 placeholder:text-zinc-500 focus:outline-none focus:border-indigo-500/70 font-mono"
            />
            {logQuery && (
              <button
                onClick={() => setLogQuery('')}
                className="absolute right-2.5 top-2 text-[11px] font-mono text-zinc-400 hover:text-zinc-200 px-1.5 py-0.5 rounded bg-zinc-900 cursor-pointer"
              >
                Clear
              </button>
            )}
          </div>

          <select
            value={logSearchScope}
            onChange={(e) => setLogSearchScope(e.target.value)}
            className="bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs text-zinc-200 focus:outline-none focus:border-indigo-500/70 cursor-pointer"
          >
            <option value="all">Scope: All Log Fields</option>
            <option value="id_type">Scope: Event ID & Type</option>
            <option value="payload">Scope: JSON Payload</option>
            <option value="headers">Scope: Request Headers</option>
            <option value="response">Scope: Receiver Response</option>
          </select>

          <button
            disabled={live}
            onClick={onExportLogs}
            className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs font-medium text-zinc-200 cursor-pointer"
          >
            <Download className="w-3.5 h-3.5 text-zinc-400" />
            Export JSON
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={logStatusFilter}
              onChange={(e) => setLogStatusFilter(e.target.value)}
              className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-300 cursor-pointer"
            >
              <option value="All">Status: All</option>
              <option value="Delivered">Delivered</option>
              <option value="Retrying">Retrying</option>
              <option value="Failed / DLQ">Failed / DLQ</option>
            </select>

            <select
              value={logHttpClassFilter}
              onChange={(e) => setLogHttpClassFilter(e.target.value)}
              className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-300 cursor-pointer"
            >
              <option value="All">HTTP: All Codes</option>
              <option value="2xx">2xx Success</option>
              <option value="429">429 Throttled</option>
              <option value="5xx">5xx Receiver Error</option>
            </select>

            <select
              value={logSourceFilter}
              onChange={(e) => setLogSourceFilter(e.target.value)}
              className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-300 cursor-pointer"
            >
              <option value="All">Source: All</option>
              <option value="Stripe">Stripe</option>
              <option value="Paystack">Paystack</option>
              <option value="Resend">Resend</option>
              <option value="GitHub">GitHub</option>
              <option value="Internal">Internal</option>
            </select>

            <select
              value={logDestinationFilter}
              onChange={(e) => setLogDestinationFilter(e.target.value)}
              className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-300 cursor-pointer"
            >
              <option value="All">Destination: All</option>
              {endpoints.map((ep) => (
                <option key={ep.id} value={ep.id}>
                  {ep.name}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-1.5 text-[11px]">
            <span className="text-zinc-500 font-mono">Quick:</span>
            {['invoice.paid', '429', '503', 'NGN'].map((chip) => (
              <button
                key={chip}
                onClick={() => setLogQuery(chip)}
                className="px-2 py-0.5 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 font-mono text-zinc-300 cursor-pointer"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
        <div className="px-4 py-2.5 border-b border-zinc-800/90 bg-[#0c0c0e] flex items-center justify-between text-xs text-zinc-400">
          <span>
            Showing <strong className="text-zinc-100 font-mono">{filteredEvents.length}</strong> of{' '}
            <span className="font-mono">{totalEventsCount}</span> indexed events ({historyDays}-day retention)
          </span>
          <span className="font-mono text-[11px] text-zinc-500">Click any row to inspect payload & attempts</span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500">
                <th className="py-2.5 px-4">Delivery State</th>
                <th className="py-2.5 px-4">Event & Payload Preview</th>
                <th className="py-2.5 px-4">Destination</th>
                <th className="py-2.5 px-4">HTTP / Latency</th>
                <th className="py-2.5 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70 text-xs">
              {filteredEvents.map((ev) => {
                const snippet = JSON.stringify(ev.payload);
                return (
                  <tr
                    key={ev.id}
                    onClick={() => onSelectEvent(ev.id)}
                    className="hover:bg-zinc-900/60 transition-colors cursor-pointer"
                  >
                    <td className="py-3 px-4 align-top">
                      <StatusPill status={ev.status} />
                      <div className="text-[10px] font-mono text-zinc-500 mt-1">{ev.relativeTime}</div>
                    </td>
                    <td className="py-3 px-4 max-w-md">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-mono font-medium text-zinc-100">
                          <HighlightText text={ev.id} query={logQuery} />
                        </span>
                        <span className="px-1.5 py-0.5 rounded bg-indigo-500/12 text-indigo-300 font-mono text-[11px]">
                          <HighlightText text={ev.eventType} query={logQuery} />
                        </span>
                        <span className="text-[11px] text-zinc-500">via {ev.source}</span>
                      </div>
                      <div className="mt-1 font-mono text-[11px] text-zinc-400 truncate bg-[#09090b] px-2 py-1 rounded border border-zinc-800/80">
                        <HighlightText text={snippet} query={logQuery} />
                      </div>
                    </td>
                    <td className="py-3 px-4 align-top">
                      <div className="text-zinc-200 font-medium">
                        <HighlightText text={ev.destinationName} query={logQuery} />
                      </div>
                      <div className="font-mono text-[11px] text-zinc-500 truncate max-w-[220px]">
                        <HighlightText text={ev.destinationUrl} query={logQuery} />
                      </div>
                    </td>
                    <td className="py-3 px-4 align-top font-mono">
                      <span
                        className={
                          ev.httpCode >= 200 && ev.httpCode < 300
                            ? 'text-emerald-400'
                            : ev.httpCode === 429
                            ? 'text-amber-300'
                            : 'text-rose-400'
                        }
                      >
                        HTTP {ev.httpCode}
                      </span>
                      <div className="text-[11px] text-zinc-500 mt-0.5">
                        {typeof ev.latencyMs==='number'?ev.latencyMs+'ms':ev.latencyMs} • {live?(ev.attemptCount??'—'):ev.attempts.length} att
                      </div>
                    </td>
                    <td className="py-3 px-4 align-top text-right">
                      <button
                        disabled={live}
                        onClick={(e) => {
                          e.stopPropagation();
                          if(!live)onReplayEvent(ev.id);
                        }}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                      >
                        <RotateCcw className="w-3 h-3 text-indigo-400" />
                        Replay
                      </button>
                    </td>
                  </tr>
                );
              })}
              {filteredEvents.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-12 text-center text-zinc-500">
                    No log entries match your current query and facet filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// 6. MODULAR EVENT INSPECTOR DRAWER (Target: src/components/delivery-inspector.tsx)
// ============================================================================
export function EventInspectorDrawer({ selectedEvent, copiedId, onCopy, onReplay, onClose, live=false }) {
  useEffect(() => {
    if (!selectedEvent) return;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [selectedEvent, onClose]);

  if (!selectedEvent) return null;

  const timing = selectedEvent.timing || { dnsMs: 0, tcpMs: 0, tlsMs: 0, receiverMs: 0 };
  const attempts = selectedEvent.attempts || [];

  return (
    <div
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-xs flex justify-end"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl bg-[#0e0e11] border-l border-zinc-800 h-full flex flex-col justify-between overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="p-4 border-b border-zinc-800 flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <StatusPill status={selectedEvent.status} />
              <span className="font-mono text-xs text-zinc-200">{selectedEvent.id}</span>
            </div>
            <p className="text-xs text-zinc-400 mt-1">
              {selectedEvent.eventType} → {selectedEvent.destinationName}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={live}
              onClick={() => onReplay(selectedEvent.id)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              Replay Event
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 text-zinc-400 cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            <div className="p-2.5 rounded-lg bg-[#141418] border border-zinc-800">
              <span className="text-[10px] font-mono uppercase text-zinc-500 block">HMAC Auth</span>
              <span className="font-mono text-emerald-400 mt-0.5 block">{live?'—':'Verified'}</span>
            </div>
            <div className="p-2.5 rounded-lg bg-[#141418] border border-zinc-800">
              <span className="text-[10px] font-mono uppercase text-zinc-500 block">DNS / TCP / TLS</span>
              <span className="font-mono text-zinc-200 mt-0.5 block">
                {timing.dnsMs}/{timing.tcpMs}/{timing.tlsMs}ms
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-[#141418] border border-zinc-800">
              <span className="text-[10px] font-mono uppercase text-zinc-500 block">Receiver Time</span>
              <span className="font-mono text-zinc-200 mt-0.5 block">
                {timing.receiverMs}ms
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-[#141418] border border-zinc-800">
              <span className="text-[10px] font-mono uppercase text-zinc-500 block">Idempotency</span>
              <span className="font-mono text-zinc-300 truncate block mt-0.5">
                {selectedEvent.idempotencyKey}
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <h4 className="font-mono text-[11px] uppercase text-zinc-400">Delivery Attempt History</h4>
            <div className="space-y-2">
              {attempts.map((att) => (
                <div
                  key={att.attempt}
                  className="p-3 rounded-lg bg-[#141418] border border-zinc-800 flex items-start justify-between gap-3"
                >
                  <div>
                    <span className="font-mono font-semibold text-zinc-200">
                      Attempt #{att.attempt} • HTTP {att.status}
                    </span>
                    <p className="text-zinc-400 mt-0.5">{att.note}</p>
                  </div>
                  <span className="font-mono text-[11px] text-zinc-500 shrink-0">
                    {att.timestamp} ({att.durationMs}ms)
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <h4 className="font-mono text-[11px] uppercase text-zinc-400">Outbound HTTP Headers</h4>
              <button
                type="button"
                onClick={() => onCopy(JSON.stringify(selectedEvent.headers, null, 2), 'hdr')}
                className="text-[11px] font-mono text-indigo-400 hover:text-indigo-300 cursor-pointer"
              >
                {copiedId === 'hdr' ? 'Copied' : 'Copy JSON'}
              </button>
            </div>
            <pre className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-zinc-300 overflow-x-auto">
              {JSON.stringify(selectedEvent.headers, null, 2)}
            </pre>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <h4 className="font-mono text-[11px] uppercase text-zinc-400">Event JSON Payload</h4>
              <button
                type="button"
                onClick={() => onCopy((selectedEvent.payloadIsRaw?selectedEvent.payload:JSON.stringify(selectedEvent.payload, null, 2)), 'pay')}
                className="text-[11px] font-mono text-indigo-400 hover:text-indigo-300 cursor-pointer"
              >
                {copiedId === 'pay' ? 'Copied' : 'Copy Payload'}
              </button>
            </div>
            <pre className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-emerald-300 overflow-x-auto">
              {(selectedEvent.payloadIsRaw?selectedEvent.payload:JSON.stringify(selectedEvent.payload, null, 2))}
            </pre>
          </div>
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// MAIN APPLICATION SHELL (Target: src/app/dashboard/layout.tsx + page.tsx)
// ============================================================================
// Separate, versioned preview namespaces. Never migrate the former shared state.
// Each environment mounts its own application instance; dialogs and pending
// asynchronous work cannot carry over when the user switches environments.
const EMPTY_RESOURCE_LIST = Object.freeze([]);
const INITIAL_SCOPE = 'Testing:' + INITIAL_PROJECTS[0].id;
const STORAGE_PREFIX = 'hookstride.dashboard.preview.v2';
const LiveStateContext = createContext(false);
function slugSafe(name) { return /[a-z0-9]/i.test(name); }
function generatePreviewSigningSecret() {
  return 'whsec_' + Array.from(crypto.getRandomValues(new Uint8Array(32)), byte => byte.toString(16).padStart(2, '0')).join('');
}
function storageKey(environment, field) {
  return STORAGE_PREFIX + ':' + environment + ':' + field;
}
function readPreviewState(environment, field, initial) {
  try {
    const stored = window.localStorage.getItem(storageKey(environment, field));
    if (stored !== null) return JSON.parse(stored);
  } catch (error) {
    console.error('Unable to read dashboard preview state', error);
  }
  return initial;
}
function usePersistentState(environment, field, initial) {
  // Mounted only after hydration; storage is never accessed during SSR.
  const live = useContext(LiveStateContext);
  const [value, setValue] = useState(() => live ? initial : readPreviewState(environment, field, initial));
  useEffect(() => {
    if (live) return;
    try {
      window.localStorage.setItem(storageKey(environment, field), JSON.stringify(value));
    } catch (error) {
      console.error('Unable to persist dashboard preview state', error);
      window.dispatchEvent(new CustomEvent('hookstride-preview-storage-error'));
    }
  }, [environment, field, value, live]);
  return [value, live&&field!=='selected-project'?()=>{}:setValue];
}
// Configurations are stored in a map of project IDs, inside the environment namespace.
// Never save a draft from the old project into the newly selected project's key.
function useScopedValue(scope, field, initial) {
  const environment = scope.split(':')[0];
  const [records, setRecords] = usePersistentState(environment, field, {});
  const value = Object.prototype.hasOwnProperty.call(records, scope) ? records[scope] : initial;
  const setValue = useCallback(update => {
    setRecords(previous => {
      const current = Object.prototype.hasOwnProperty.call(previous, scope) ? previous[scope] : initial;
      return { ...previous, [scope]: typeof update === 'function' ? update(current) : update };
    });
  }, [scope, initial, setRecords]);
  const removeProject = useCallback(projectId => {
    setRecords(previous => {
      const next = { ...previous };
      delete next[environment + ':' + projectId];
      return next;
    });
  }, [environment, setRecords]);
  return [value, setValue, removeProject];
}
function useScopedList(scope, field, seed) {
  const environment = scope.split(':')[0];
  const [records, setRecords] = usePersistentState(environment, field, seed);
  const items = records[scope] || EMPTY_RESOURCE_LIST;
  const setItems = useCallback((update) => {
    setRecords(previous => {
      const current = previous[scope] || EMPTY_RESOURCE_LIST;
      const next = typeof update === 'function' ? update(current) : update;
      return { ...previous, [scope]: next };
    });
  }, [scope, setRecords]);
  const removeProject = useCallback((projectId) => {
    setRecords(previous => {
      const next = { ...previous };
      delete next[environment + ':' + projectId];
      return next;
    });
  }, [environment, setRecords]);
  return [items, setItems, removeProject, records];
}

export default function App({ initialEnvironment = 'Testing', authenticated = false } = {}) {
  const [ready, setReady] = useState(false);
  const [activeEnvironment, setActiveEnvironment] = useState(initialEnvironment);
  const [activeNav, setActiveNav] = useState('overview');
  useEffect(() => {
    setReady(true);
  }, []);
  if (!ready) return <div className="hs-dashboard min-h-screen bg-[#09090b]" aria-busy="true" />;
  const live = authenticated && activeEnvironment === 'Production';
  return <LiveStateContext.Provider value={live}><EnvironmentDashboard key={activeEnvironment} live={live} authenticated={authenticated} activeEnvironment={activeEnvironment} setActiveEnvironment={setActiveEnvironment} activeNav={activeNav} setActiveNav={setActiveNav} /></LiveStateContext.Provider>;
}

function EnvironmentDashboard({ activeEnvironment, setActiveEnvironment, activeNav, setActiveNav, live, authenticated }) {
  const liveInventory = useLiveInventory(authenticated);
  const [projectSaving, setProjectSaving] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [probingRoute, setProbingRoute] = useState(false);
  const [storageError, setStorageError] = useState(false);
  useEffect(() => {
    const notify = () => setStorageError(true);
    window.addEventListener('hookstride-preview-storage-error', notify);
    return () => window.removeEventListener('hookstride-preview-storage-error', notify);
  }, []);

  const isSandboxEnv = activeEnvironment === 'Testing';

  // User Account Management State
  const [previewUserAccount, setUserAccount] = usePersistentState(activeEnvironment, 'account', isSandboxEnv ? INITIAL_USER_ACCOUNT : { id: 'preview_account', fullName: 'Preview account', email: 'preview@example.invalid', pendingEmail: '', authProvider: 'Not connected', createdAt: '—', activeSessions: [] });
  const userAccount = authenticated ? {...liveInventory.account,activeSessions:[],pendingEmail:'',authProvider:'—',createdAt:'—'} : previewUserAccount;
  const [profileNameInput, setProfileNameInput] = useState(userAccount.fullName);
  const [newEmailInput, setNewEmailInput] = useState('');
  const [emailVerifyCode, setEmailVerifyCode] = useState('');
  const [previewEmailChallenge, setPreviewEmailChallenge] = useState(null);
  const [showDeleteAccountModal, setShowDeleteAccountModal] = useState(false);
  const [deleteAccountConfirmText, setDeleteAccountConfirmText] = useState('');
  const [previewAccountDeleted, setAccountDeletedScreen] = usePersistentState(activeEnvironment, 'account-deleted', false);
  const accountDeletedScreen = !authenticated && previewAccountDeleted;

  // Workspace & Project State
  const [workspace, setWorkspace] = usePersistentState(activeEnvironment, 'workspace', isSandboxEnv ? INITIAL_WORKSPACE : { id: 'preview_workspace', name: 'Workspace', slug: 'workspace', dataPlaneStatus: 'Not connected', tenantIsolation: 'Preview' });
  const [workspaceNameInput, setWorkspaceNameInput] = useState(workspace.name);
  const [previewProjects, setProjects] = usePersistentState(activeEnvironment, 'projects', isSandboxEnv ? INITIAL_PROJECTS.map(p => ({ ...p, environment: 'Testing' })) : []);
  const projects = live ? liveInventory.projects : previewProjects;
  const [previewAccountUsage, setAccountUsage] = usePersistentState(activeEnvironment, 'account-usage', projects.reduce((sum,p) => sum + (p.eventsThisPeriod || 0),0));
  const [storedProjectId, setActiveProjectId] = usePersistentState(activeEnvironment, 'selected-project', isSandboxEnv ? INITIAL_PROJECTS[0].id : '');
  const activeProjectId = projects.some(p => p.id === storedProjectId) ? storedProjectId : (projects[0]?.id || '');
  const [showCreateProjectModal, setShowCreateProjectModal] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [projectToDelete, setProjectToDelete] = useState(null);
  const [deleteConfirmSlug, setDeleteConfirmSlug] = useState('');

  // Per-project, per-environment resources; no shared event or destination arrays.
  const scope = activeEnvironment + ':' + activeProjectId;
  const liveResources = useLiveResources(live,activeProjectId);
  const [previewSources, setSources, clearSources, sourceRecords] = useScopedList(scope, 'sources', isSandboxEnv ? { [INITIAL_SCOPE]: INITIAL_SOURCES } : {});
  const [previewEndpoints, setEndpoints, clearEndpoints, destinationRecords] = useScopedList(scope, 'destinations', isSandboxEnv ? { [INITIAL_SCOPE]: INITIAL_ENDPOINTS } : {});
  const [previewConnections, setConnections, clearConnections] = useScopedList(scope, 'connections', isSandboxEnv ? {
    [INITIAL_SCOPE]: INITIAL_CONNECTIONS.map(c => ({
      ...c,
      sourceId: INITIAL_SOURCES.find(src => src.name === c.sourceName)?.id,
      destinationId: INITIAL_ENDPOINTS.find(ep => ep.name === c.destinationName)?.id,
    })),
  } : {});
  const rawSources = live ? liveResources.sources : previewSources;
  const connections = live ? liveResources.connections : previewConnections;
  const [liveSecrets,setLiveSecrets]=useState({});
  const activeScopeRef=useRef(scope);activeScopeRef.current=scope;
  const endpoints = useMemo(()=>live?liveResources.destinations.map(ep=>({...ep,secret:liveSecrets[activeProjectId]?.[ep.id]||''})):previewEndpoints,[live,liveResources.destinations,previewEndpoints,liveSecrets,activeProjectId]);
  const sources = useMemo(() => rawSources.map(src => ({
    ...src, connectedDestinations: new Set(connections.filter(c => c.sourceId === src.id).map(c => c.destinationId)).size,
  })), [rawSources, connections]);
  const [issues, setIssues, clearIssues] = useScopedList(scope, 'issues', isSandboxEnv ? { [INITIAL_SCOPE]: INITIAL_ISSUES } : {});
  const [alertChannels, setAlertChannels, clearAlertChannels] = useScopedList(scope, 'alert-channels', isSandboxEnv ? { [INITIAL_SCOPE]: [
    {id:'alert_email',type:'email',target:INITIAL_USER_ACCOUNT.email,enabled:true,failure:true,recovery:true},
    {id:'alert_slack',type:'slack',target:'#webhook-alerts',enabled:true,failure:true,recovery:true},
    {id:'alert_webhook',type:'webhook',target:'https://ops.example.invalid/incidents',enabled:true,failure:true,recovery:true}
  ] } : {});
  const [supportTickets, setSupportTickets] = usePersistentState(activeEnvironment, 'support-tickets', []);
  const [previewEvents, setEvents, clearEvents] = useScopedList(scope, 'events', isSandboxEnv ? { [INITIAL_SCOPE]: INITIAL_EVENTS } : {});

  const events=live?liveResources.events:previewEvents;
  const [selectedEventId, setSelectedEventId] = useState(null);
  const [liveEventDetail,setLiveEventDetail]=useState(null);
  useEffect(()=>{
    if(!live||!activeProjectId||!selectedEventId)return;
    const controller=new AbortController();
    liveRequest('/api/dashboard/live?'+new URLSearchParams({section:'event-detail',project:activeProjectId,event:selectedEventId}),{signal:controller.signal}).then(data=>{if(!controller.signal.aborted&&data?.event?.id===selectedEventId)setLiveEventDetail({project:activeProjectId,id:selectedEventId,record:liveEventRecord(data.event,data)});}).catch(()=>{if(!controller.signal.aborted)setLiveEventDetail(null);});
    return()=>controller.abort();
  },[live,activeProjectId,selectedEventId]);

  // Inbound Sources High-Scale Filtering, View Mode & Pagination
  const [sourceQuery, setSourceQuery] = useState('');
  const [sourceProviderFilter, setSourceProviderFilter] = useState('All');
  const [sourceStatusFilter, setSourceStatusFilter] = useState('All');
  const [sourceSortBy, setSourceSortBy] = useState('volume');
  const [sourceViewMode, setSourceViewMode] = useState('table');
  const [sourcePage, setSourcePage] = useState(1);
  const [showAddSourceModal, setShowAddSourceModal] = useState(false);
  const [resourceEdit, setResourceEdit] = useState(null);
  const [resourceDelete, setResourceDelete] = useState(null);
  const [newSourceName, setNewSourceName] = useState('');
  const [newSourceProvider, setNewSourceProvider] = useState('Stripe');
  const SOURCES_PER_PAGE = 12;

  // Delivery Inspector State
  const [logQuery, setLogQuery] = useState('');
  const [logSearchScope, setLogSearchScope] = useState('all');
  const [logStatusFilter, setLogStatusFilter] = useState('All');
  const [logHttpClassFilter, setLogHttpClassFilter] = useState('All');
  const [logSourceFilter, setLogSourceFilter] = useState('All');
  const [logDestinationFilter, setLogDestinationFilter] = useState('All');

  // Overview Telemetry Window & Stream
  const [timeWindow, setTimeWindow] = useState('24h');
  const [liveStreamActive, setLiveStreamActive, clearStreamActive] = useScopedValue(scope, 'project-stream-active', true);

  // Interactive Test Webhook Studio State
  const [savedTestDestId, setTestDestId, clearTestDestination] = useScopedValue(scope, 'project-studio-destination', '');
  const testDestId = endpoints.some(ep => ep.id === savedTestDestId && ep.status !== 'Paused') ? savedTestDestId : (endpoints.find(ep => ep.status !== 'Paused')?.id || '');
  const [testSource, setTestSource, clearTestSource] = useScopedValue(scope, 'project-studio-source', 'Stripe');
  const [testEventType, setTestEventType, clearTestEventType] = useScopedValue(scope, 'project-studio-event-type', 'payment_intent.succeeded');
  const [testSimulateStatus, setTestSimulateStatus, clearTestStatus] = useScopedValue(scope, 'project-studio-status', '200');
  const [testPayloadJson, setTestPayloadJson, clearTestPayload] = useScopedValue(scope, 'project-studio-payload',
    live?'{}':JSON.stringify(
      {
        id: 'pi_3Q9xM9eZvKYlo2C1',
        object: 'payment_intent',
        amount: 4900,
        currency: 'usd',
        customer: 'cus_R92mK01x',
        metadata: { order_id: 'ord_992817' },
      },
      null,
      2
    )
  );

  // Interactive Transformation Studio State
  const [transformInputJson, setTransformInputJson, clearTransformInput] = useScopedValue(scope, 'project-transform-input',
    live?'{}':JSON.stringify(
      {
        event: 'invoice.paid',
        data: {
          customer: 'cus_R92mK01x',
          amount_paid: 1699,
          currency: 'usd',
          status: 'paid',
        },
      },
      null,
      2
    )
  );
  const [transformEnvelopeMode, setTransformEnvelopeMode, clearTransformEnvelope] = useScopedValue(scope, 'project-transform-envelope', 'envelope');
  const [transformTopicRename, setTransformTopicRename, clearTransformTopic] = useScopedValue(scope, 'project-transform-topic', live?'':'billing.invoice.settled');

  // Interactive Customer Portal Simulator State
  const [portalSubscribedEvents, setPortalSubscribedEvents, clearPortalSubscriptions] = useScopedValue(scope, 'project-portal-subscriptions', live?{}:{
    'payment.completed': true,
    'payment.failed': true,
    'refund.processed': true,
    'order.created': false,
    'subscription.cancelled': false,
  });
  const [portalMerchantUrl, setPortalMerchantUrl, clearPortalUrl] = useScopedValue(scope, 'project-portal-url',
    live?'':'https://merchant-app.example.com/webhooks'
  );
  const [portalTestReceipt,setPortalTestReceipt,clearPortalTestReceipt] = useScopedValue(scope,'project-portal-test-receipt',null);

  // Destination Creation (with Optional Auto-Replay defaults) & Secret Reveal
  const [revealedSecrets, setRevealedSecrets] = useState({});
  const [copiedId, setCopiedId] = useState(null);
  useEffect(()=>{if(live&&activeNav!=='destinations'){setLiveSecrets({});setRevealedSecrets({});}},[live,activeNav]);
  useEffect(() => {
    setSelectedEventId(null);
    setRevealedSecrets({});
    setLiveSecrets({});
    setLiveEventDetail(null);
    setSourcePage(1);
    setSourceProviderFilter('All');
    setLogDestinationFilter('All');
    setCopiedId(null);
    setLogQuery('');
    setLogStatusFilter('All');
    setLogHttpClassFilter('All');
    setLogSourceFilter('All');
    setSourceQuery('');
    setSourceStatusFilter('All');
    setShowAddSourceModal(false);
    setShowAddDestModal(false);
    setResourceEdit(null);
    setResourceDelete(null);
    setSupportPrompt('');
    setSupportReply('Ask any question about delivery retries, auto-replay policies, HMAC verification, or paste an Event ID for troubleshooting.');
  }, [scope]);
  const [showAddDestModal, setShowAddDestModal] = useState(false);
  const [newDestName, setNewDestName] = useState('');
  const [newDestUrl, setNewDestUrl] = useState('');
  const [newDestAutoReplayEnabled, setNewDestAutoReplayEnabled] = useState(!live);
  const [newDestAutoReplayMode, setNewDestAutoReplayMode] = useState('on-recovery');
  const [newDestAutoReplayMaxAttempts, setNewDestAutoReplayMaxAttempts] = useState(5);

  // Team, Security, Billing & Flex Credits State
  const [teamMembers, setTeamMembers] = usePersistentState(activeEnvironment, 'team', isSandboxEnv ? INITIAL_TEAM : []);
  const [inviteEmail, setInviteEmail] = useState('');
  const [inviteRole, setInviteRole] = useState('Developer');
  const [memberToRemove,setMemberToRemove] = useState(null);
  const [apiKeys, setApiKeys, clearApiKeys, keyRecords] = useScopedList(scope, 'api-keys', isSandboxEnv ? {
    [INITIAL_SCOPE]: [{
      id: 'key_01', name: 'Primary Backend Worker', prefix: 'hs_test_9a4f1c...',
      last4: '8e2b', scopes: ['webhooks:write', 'webhooks:read', 'replay:execute'],
      createdAt: '2026-11-02', expiresAt: '2027-05-02', status: 'active',
    }],
  } : {});
  const projectInventory = useMemo(() => live ? projects : projects.map(p => {
    const key = activeEnvironment + ':' + p.id;
    return {...p, destinationsCount:(destinationRecords[key] || []).length, sourcesCount:(sourceRecords[key] || []).length, activeKeysCount:(keyRecords[key] || []).filter(k=>k.status==='active' && (!k.expiresAt || k.expiresAt >= new Date().toISOString().slice(0,10))).length};
  }),[live,projects,activeEnvironment,destinationRecords,sourceRecords,keyRecords]);
  const [mfaEnabled, setMfaEnabled] = usePersistentState(activeEnvironment, 'mfa', true);
  const [ssrfProtection, setSsrfProtection] = usePersistentState(activeEnvironment, 'ssrf', true);
  const [payloadRedaction, setPayloadRedaction] = usePersistentState(activeEnvironment, 'redaction', true);
  const [previewPlanId, setCurrentPlanId] = usePersistentState(activeEnvironment, 'plan', isSandboxEnv ? 'team' : 'free');
  const [flexCreditsChoice, setFlexCreditsChoice] = useState(50000);
  const [previewFlexBalance, setFlexPurchasedBalance] = usePersistentState(activeEnvironment, 'flex-balance', isSandboxEnv ? 50000 : 0);
  const [billingRecords, setBillingRecords] = usePersistentState(activeEnvironment, 'billing', isSandboxEnv ? INITIAL_BILLING_RECORDS : []);
  const [supportPrompt, setSupportPrompt] = useState('');
  const [supportReply, setSupportReply] = useState(
    'Ask any question about delivery retries, auto-replay policies, HMAC verification, or paste an Event ID for troubleshooting.'
  );

  // Toast Feedback Banner
  const [toast, setToast] = useState(null);

  const activeProject = useMemo(
    () => projects.find((p) => p.id === activeProjectId) || projects[0] || null,
    [projects, activeProjectId]
  );

  const hasProjects = projects.length > 0 && activeProject !== null;
  const liveMembership = liveInventory.memberships.find(m => m.account_id === activeProject?.accountId) || (liveInventory.memberships.length === 1 ? liveInventory.memberships[0] : null);
  const canCreateLive = liveInventory.status === 'ready' && liveInventory.capabilities?.create === true && ['owner', 'admin'].includes(liveMembership?.role) && liveMembership?.can_create_project !== false;

  const allowance=liveResources.overview?.usage?.allowance;
  const currentPlanId=live?(allowance?.effective_plan||'unknown'):previewPlanId;
  const flexPurchasedBalance=live?(typeof allowance?.flex_credits_remaining==='number'?allowance.flex_credits_remaining:0):previewFlexBalance;
  const accountUsage=live?(typeof allowance?.events_used==='number'?allowance.events_used:0):previewAccountUsage;
  const currentPlan = useMemo(
    () => PLAN_TIERS.find((p) => p.id === currentPlanId) || (live?{...PLAN_TIERS[0],id:'unknown',name:'—',destinationLimit:'—',historyDays:'—',quotaLimit:0}:PLAN_TIERS[2]),
    [currentPlanId,live]
  );
  useEffect(()=>{if(live)setWorkspaceNameInput(liveMembership?.account_name||'');if(authenticated)setProfileNameInput(liveInventory.account.fullName||'');},[live,authenticated,liveMembership?.account_name,liveInventory.account.fullName]);

  const recordAccepted = useCallback(() => {
    setAccountUsage(prev => prev + 1);
    setProjects(prev => prev.map(p => p.id === activeProjectId ? {...p,eventsThisPeriod:(p.eventsThisPeriod || 0)+1} : p));
    if (currentPlanId === 'flex') setFlexPurchasedBalance(prev => Math.max(0,prev-1));
  }, [activeProjectId,currentPlanId,setAccountUsage,setProjects,setFlexPurchasedBalance]);
  const effectiveQuotaLimit = useMemo(
    () => (currentPlanId === 'flex' ? flexPurchasedBalance : live?(typeof allowance?.event_quota==='number'?allowance.event_quota:0):currentPlan.quotaLimit),
    [currentPlanId, flexPurchasedBalance, currentPlan.quotaLimit,live,allowance?.event_quota]
  );

  const flexCreditAmount = Number(flexCreditsChoice);
  const validFlexAmount = Number.isSafeInteger(flexCreditAmount) && flexCreditAmount >= 5000 && flexCreditAmount <= 1000000000 && flexCreditAmount % 5000 === 0;
  const flexComputedPrice = validFlexAmount ? ((flexCreditAmount / FLEX_UNIT_CREDITS) * FLEX_UNIT_PRICE).toFixed(2) : '—';

  const triggerToast = (title, message) => {
    setToast({ title, message });
    setTimeout(() => {
      setToast((prev) => (prev?.title === title ? null : prev));
    }, 4000);
  };

  const copyToClipboard = async (text, id) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1800);
    } catch {
      triggerToast('Clipboard Unavailable', 'Select the value and copy it manually.');
    }
  };

  // Simulated Live Event Stream when active (Testing Sandbox only when projects & endpoints exist)
  useEffect(() => {
    if (accountDeletedScreen || !liveStreamActive || !isSandboxEnv || !hasProjects || endpoints.length === 0) return;
    const interval = setInterval(() => {
      const availableEndpoints = endpoints.filter(ep => ep.status === 'Active' && ep.circuitState === 'Closed');
      if (!availableEndpoints.length) return;
      const sampleTypes = [
        { source: 'Stripe', type: 'charge.succeeded', ep: availableEndpoints[0], code: 200, status: 'Delivered' },
        { source: 'Paystack', type: 'transfer.success', ep: availableEndpoints[0], code: 200, status: 'Delivered' },
        { source: 'GitHub', type: 'push', ep: availableEndpoints[1] || availableEndpoints[0], code: 202, status: 'Delivered' },
        { source: 'Resend', type: 'email.delivered', ep: availableEndpoints[2] || availableEndpoints[0], code: 200, status: 'Delivered' },
      ];
      const pick = sampleTypes[Math.floor(Math.random() * sampleTypes.length)];
      if (!pick.ep) return;
      const randId = `evt_01${crypto.randomUUID().replaceAll('-', '')}`;
      const latency = 72 + Math.floor(Math.random() * 95);
      const newEvt = {
        id: randId,
        direction: 'Inbound -> Outbound',
        source: pick.source,
        eventType: pick.type,
        destinationId: pick.ep.id,
        destinationName: pick.ep.name,
        destinationUrl: pick.ep.url,
        status: pick.status,
        httpCode: pick.code,
        latencyMs: latency,
        timing: { dnsMs: 4, tcpMs: 8, tlsMs: 14, receiverMs: latency - 26 },
        signatureVerified: true,
        idempotencyKey: `idem_${crypto.randomUUID()}`,
        timestamp: new Date().toISOString(),
        relativeTime: 'just now',
        attempts: [
          {
            attempt: 1,
            timestamp: new Date().toTimeString().split(' ')[0],
            status: pick.code,
            durationMs: latency,
            note: 'OK — Receipt acknowledged by receiver',
          },
        ],
        headers: {
          'Content-Type': 'application/json',
          'X-HookStride-Event-Id': randId,
          'X-HookStride-Signature': 't=1734288500,v1=7a8b9c0d1e2f3a4b5c6d7e8f9a0b1c2d',
          'X-HookStride-Attempt': '1',
        },
        payload: {
          event: pick.type,
          source: pick.source.toLowerCase(),
          project: activeProject?.slug || 'default',
          processed_at: new Date().toISOString(),
        },
      };
      setEvents((prev) => [newEvt, ...prev]);
      recordAccepted();
    }, 6500);
    return () => clearInterval(interval);
  }, [accountDeletedScreen, liveStreamActive, isSandboxEnv, hasProjects, endpoints, activeProject?.slug, setEvents, recordAccepted]);

  // Environment-aware event stream (Testing isolates mock data)
  const envScopedEvents = useMemo(() => {
    if (!isSandboxEnv) return events.map(ev => ({...ev,relativeTime:relativeEventTime(ev.timestamp,Date.now())}));
    return events.map((ev) => ({
      ...ev,
      id: ev.id.replace('evt_01', 'evt_test_'),
      headers: {...ev.headers,'X-HookStride-Event-Id':ev.id.replace('evt_01','evt_test_')},
      relativeTime: relativeEventTime(ev.timestamp,Date.now()),
    }));
  }, [events, isSandboxEnv]);

  // Match selectedEvent against envScopedEvents (or fallback raw events) so clicking any row always opens the drawer
  const selectedEvent = useMemo(
    () =>
      (live ? (liveEventDetail?.project===activeProjectId&&liveEventDetail?.id===selectedEventId?liveEventDetail.record:null) : null) ||
      envScopedEvents.find((e) => e.id === selectedEventId) ||
      events.find((e) => e.id === selectedEventId) ||
      null,
    [envScopedEvents, events, selectedEventId,live,liveEventDetail,activeProjectId]
  );

  // Delivery Inspector Filtering Engine
  const filteredEvents = useMemo(() => {
    return envScopedEvents.filter((ev) => {
      if (logStatusFilter !== 'All' && ev.status !== logStatusFilter) return false;
      if (logSourceFilter !== 'All' && ev.source !== logSourceFilter) return false;
      if (logDestinationFilter !== 'All' && ev.destinationId !== logDestinationFilter) return false;
      if (logHttpClassFilter === '2xx' && (typeof ev.httpCode!=='number'||ev.httpCode < 200 || ev.httpCode >= 300)) return false;
      if (logHttpClassFilter === '429' && ev.httpCode !== 429) return false;
      if (logHttpClassFilter === '5xx' && (typeof ev.httpCode!=='number'||ev.httpCode < 500)) return false;

      if (logQuery.trim()) {
        const q = logQuery.toLowerCase();
        const idTypeBlob = `${ev.id} ${ev.eventType} ${ev.destinationName} ${ev.destinationUrl} ${ev.idempotencyKey}`.toLowerCase();
        const payloadBlob = JSON.stringify(ev.payload).toLowerCase();
        const headersBlob = JSON.stringify(ev.headers).toLowerCase();
        const responseBlob = ev.attempts.map((a) => `${a.status} ${a.note}`).join(' ').toLowerCase();

        if (logSearchScope === 'id_type') return idTypeBlob.includes(q);
        if (logSearchScope === 'payload') return payloadBlob.includes(q);
        if (logSearchScope === 'headers') return headersBlob.includes(q);
        if (logSearchScope === 'response') return responseBlob.includes(q);
        return (
          idTypeBlob.includes(q) ||
          payloadBlob.includes(q) ||
          headersBlob.includes(q) ||
          responseBlob.includes(q)
        );
      }
      return true;
    });
  }, [
    envScopedEvents,
    logQuery,
    logSearchScope,
    logStatusFilter,
    logHttpClassFilter,
    logSourceFilter,
    logDestinationFilter,
  ]);

  const dlqEvents = useMemo(
    () => envScopedEvents.filter((e) => e.status === 'Failed / DLQ' || e.status === 'Retrying'),
    [envScopedEvents]
  );

  const replayAccess = replayEntitlements(currentPlanId);
  const autoReplayEnabledCount = replayAccess.automatic ? endpoints.filter(ep => ep.autoReplay?.enabled).length : 0;
  // The preview has no network receiver. Recovery is simulated only after an
  // explicit recovery action or a scheduled sweep against an active endpoint.
  useEffect(() => {
    if (!isSandboxEnv || !hasProjects || accountDeletedScreen || !replayAccess.automatic) return;
    const timer = setInterval(() => {
      setEvents(previous => recoverPreviewEvents(previous, endpoints, 'scheduled', Date.now()));
    }, 15000);
    return () => clearInterval(timer);
  }, [isSandboxEnv, hasProjects, accountDeletedScreen, replayAccess.automatic, endpoints, setEvents]);

  // Filtered, Sorted & Paginated Inbound Sources
  const filteredSources = useMemo(() => {
    const q = sourceQuery.trim().toLowerCase();
    return sources
      .filter((src) => {
        if (sourceProviderFilter !== 'All' && src.provider !== sourceProviderFilter) return false;
        if (sourceStatusFilter !== 'All' && src.status !== sourceStatusFilter) return false;
        if (q) {
          const hay = `${src.name} ${src.id} ${src.provider} ${src.ingestUrl} ${src.verification}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      })
      .sort((a, b) => {
        if (sourceSortBy === 'volume') return b.accepted24h - a.accepted24h;
        if (sourceSortBy === 'routes') return b.connectedDestinations - a.connectedDestinations;
        return a.name.localeCompare(b.name);
      });
  }, [sources, sourceQuery, sourceProviderFilter, sourceStatusFilter, sourceSortBy]);

  const totalSourcePages = Math.max(1, Math.ceil(filteredSources.length / SOURCES_PER_PAGE));
  useEffect(() => { setSourcePage(prev => Math.min(prev,totalSourcePages)); }, [totalSourcePages]);
  const paginatedSources = useMemo(() => {
    const safePage = Math.min(sourcePage, totalSourcePages);
    const start = (safePage - 1) * SOURCES_PER_PAGE;
    return filteredSources.slice(start, start + SOURCES_PER_PAGE);
  }, [filteredSources, sourcePage, totalSourcePages]);

  const sourceProviderCounts = useMemo(() => {
    const counts = { All: sources.length };
    sources.forEach((s) => {
      counts[s.provider] = (counts[s.provider] || 0) + 1;
    });
    return counts;
  }, [sources]);

  // Computed Transformation Preview
  const transformedOutputPreview = useMemo(() => {
    try {
      const parsed = JSON.parse(transformInputJson);
      if (transformEnvelopeMode === 'passthrough') {
        return JSON.stringify(parsed, null, 2);
      }
      return JSON.stringify(
        {
          hookstride_schema: '2026-12',
          topic: transformTopicRename || parsed.event || 'custom.event',
          account_ref: parsed?.data?.customer || 'cus_unknown',
          settled_minor_units: parsed?.data?.amount_paid ?? 0,
          currency: (parsed?.data?.currency || 'usd').toUpperCase(),
        },
        null,
        2
      );
    } catch {
      return '// Invalid JSON input — fix syntax on the left to preview output';
    }
  }, [transformInputJson, transformEnvelopeMode, transformTopicRename]);

  // ============================================================================
  // BILLING & FLEX CREDITS PURCHASE HANDLER
  // ============================================================================
  const handlePurchaseFlexCredits = (e) => {
    e?.preventDefault();
    if (!validFlexAmount) { triggerToast('Invalid credit amount', 'Enter a whole multiple of 5,000 credits between 5,000 and 1,000,000,000.'); return; }
    const creditsToBuy = flexCreditAmount;
    const totalPrice = ((creditsToBuy / FLEX_UNIT_CREDITS) * FLEX_UNIT_PRICE).toFixed(2);
    const nextBalance =
      currentPlanId === 'flex' ? flexPurchasedBalance + creditsToBuy : creditsToBuy;
    if (!Number.isSafeInteger(nextBalance)) { triggerToast('Balance limit', 'The preview balance cannot safely represent this purchase.'); return; }

    setCurrentPlanId('flex');
    setFlexPurchasedBalance(nextBalance);
    setBillingRecords((prev) => [
      {
        id: `bill_${crypto.randomUUID()}`,
        date: new Date().toISOString().split('T')[0],
        description: `Flex Prepaid Credit Pack (+${creditsToBuy.toLocaleString()} non-expiring credits)`,
        reference: `PREVIEW_FLEX_${crypto.randomUUID().slice(0,8)}`,
        amount: `$${totalPrice}`,
        status: 'Active',
      },
      ...prev,
    ]);
    triggerToast(
      'Preview credits added',
      `Added ${creditsToBuy.toLocaleString()} non-expiring credits ($${totalPrice}). Active balance: ${nextBalance.toLocaleString()} events.`
    );
  };

  // ============================================================================
  // ACCOUNT MANAGEMENT HANDLERS
  // ============================================================================
  const handleSaveProfileName = (e) => {
    e.preventDefault();
    if (authenticated) return;
    if (!profileNameInput.trim()) return;
    const trimmed = profileNameInput.trim();
    setUserAccount((prev) => ({ ...prev, fullName: trimmed }));
    setTeamMembers((prev) =>
      prev.map((m) => (m.id === 'mem_01' ? { ...m, name: trimmed } : m))
    );
    triggerToast('Profile Updated', 'Your display name has been updated across your workspace.');
  };

  const handleRequestEmailChange = (e) => {
    e.preventDefault();
    if (authenticated) return;
    const targetEmail = newEmailInput.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(targetEmail)) {
      triggerToast('Invalid Email', 'Please enter a valid email address.');
      return;
    }
    if (targetEmail === userAccount.email.toLowerCase()) {
      triggerToast('Same Email', 'The new email matches your current primary email.');
      return;
    }
    // Unauthenticated demonstration only. Never authenticate a real account locally.
    const sample = new Uint32Array(1);
    const ceiling = Math.floor(2 ** 32 / 900000) * 900000;
    do { crypto.getRandomValues(sample); } while (sample[0] >= ceiling);
    const code = String(100000 + (sample[0] % 900000));
    setPreviewEmailChallenge({email:targetEmail, code, expiresAt:Date.now()+600000, attempts:0});
    setUserAccount((prev) => ({ ...prev, pendingEmail: targetEmail }));
    setNewEmailInput('');
    setEmailVerifyCode('');
    triggerToast(
      'Verification challenge created',
      `A local verification challenge was created for ${targetEmail}. No email was sent.`
    );
  };

  const handleVerifyNewEmail = (e) => {
    e.preventDefault();
    if (authenticated) return;
    if (!userAccount.pendingEmail) return;
    const challenge = previewEmailChallenge;
    if (!challenge || challenge.email !== userAccount.pendingEmail || challenge.expiresAt <= Date.now() || challenge.attempts >= 5) {
      setPreviewEmailChallenge(null);
      setUserAccount(prev => ({...prev,pendingEmail:''}));
      setEmailVerifyCode('');
      triggerToast('Challenge expired', 'Request a new verification code.');
      return;
    }
    if (emailVerifyCode.trim() !== challenge.code) {
      setPreviewEmailChallenge(prev => ({...prev,attempts:prev.attempts+1}));
      triggerToast('Invalid Code', 'The verification code does not match.');
      return;
    }
    const confirmedEmail = userAccount.pendingEmail;
    setPreviewEmailChallenge(null);
    setUserAccount((prev) => ({
      ...prev,
      email: confirmedEmail,
      pendingEmail: '',
    }));
    setTeamMembers((prev) =>
      prev.map((m) => (m.id === 'mem_01' ? { ...m, email: confirmedEmail } : m))
    );
    setEmailVerifyCode('');
    triggerToast(
      'Primary Email Updated',
      `Preview profile email updated to ${confirmedEmail}; no real account changed.`
    );
  };

  const handleRevokeSession = (sessionId) => {
    if (authenticated) return;
    setUserAccount((prev) => ({
      ...prev,
      activeSessions: prev.activeSessions.filter((s) => s.id !== sessionId),
    }));
    triggerToast('Session Revoked', 'Preview session removed; no real device was signed out.');
  };

  const handleConfirmDeleteAccount = (e) => {
    e.preventDefault();
    if (authenticated) return;
    if (deleteAccountConfirmText.trim() !== userAccount.email) {
      triggerToast('Confirmation Mismatch', `Type "${userAccount.email}" exactly to confirm.`);
      return;
    }
    setShowDeleteAccountModal(false);
    for (const project of projects) {
      clearSources(project.id); clearEndpoints(project.id); clearConnections(project.id); clearIssues(project.id); clearEvents(project.id); clearApiKeys(project.id); clearProjectConfiguration(project.id);
    }
    setProjects([]); setActiveProjectId(''); setTeamMembers([]); setBillingRecords([]); setSupportTickets([]);
    setPreviewEmailChallenge(null);
    setCurrentPlanId('free'); setFlexPurchasedBalance(0); setAccountUsage(0);
    setMfaEnabled(true); setSsrfProtection(true); setPayloadRedaction(true);
    setWorkspace({id:'preview_workspace',name:'Workspace',slug:'workspace',dataPlaneStatus:'Not connected',tenantIsolation:'Preview'});
    setUserAccount({id:'preview_account',fullName:'Preview account',email:'preview@example.invalid',pendingEmail:'',authProvider:'Not connected',createdAt:'—',activeSessions:[]});
    setAccountDeletedScreen(true);
  };

  // ============================================================================
  // ACTION HANDLERS
  // ============================================================================
  const handleDispatchTestWebhook = (e) => {
    e?.preventDefault();
    if (!isSandboxEnv) {
      triggerToast('Testing Only', 'Switch to Testing to simulate delivery. Production has no connected data flow.');
      return;
    }
    if (!testEventType.trim()) { triggerToast('Event type required','Enter the event type before dispatching.'); return; }
    if (endpoints.filter(ep => ep.status !== 'Paused').length === 0) {
      triggerToast(
        'No Destination Configured',
        'Register at least one destination endpoint before sending test events.'
      );
      return;
    }
    let parsedPayload = {};
    try {
      parsedPayload = JSON.parse(testPayloadJson);
    } catch {
      triggerToast('Invalid JSON Payload', 'Please fix the JSON syntax before dispatching.');
      return;
    }

    const dest = endpoints.find(ep => ep.id === testDestId && ep.status !== 'Paused');
    if (!dest) { triggerToast('Destination unavailable','Select an active destination.'); return; }
    const httpCode = Number(testSimulateStatus);
    const status =
      httpCode >= 200 && httpCode < 300
        ? 'Delivered'
        : httpCode === 429
        ? 'Retrying'
        : 'Failed / DLQ';
    const newId = `evt_01${crypto.randomUUID().replaceAll('-', '')}`;
    const latency = httpCode === 200 ? 89 : 512;

    const dispatched = {
      id: newId,
      direction: 'Test Studio',
      source: testSource,
      eventType: testEventType,
      destinationId: dest.id,
      destinationName: dest.name,
      destinationUrl: dest.url,
      status,
      httpCode,
      latencyMs: latency,
      timing: { dnsMs: 3, tcpMs: 7, tlsMs: 14, receiverMs: latency - 24 },
      signatureVerified: true,
      idempotencyKey: `idem_test_${crypto.randomUUID()}`,
      timestamp: new Date().toISOString(),
      relativeTime: 'just now',
      attempts: [
        {
          attempt: 1,
          timestamp: new Date().toTimeString().split(' ')[0],
          status: httpCode,
          durationMs: latency,
          note:
            httpCode === 200
              ? 'Test Studio — 200 OK acknowledged by receiver'
              : dest.autoReplay?.enabled
              ? `Test Studio — Simulated HTTP ${httpCode}; queued for Auto-Replay (${dest.autoReplay.mode})`
              : `Test Studio — Simulated HTTP ${httpCode}; parked in DLQ (Manual Replay only)`,
        },
      ],
      headers: {
        'Content-Type': 'application/json',
        'X-HookStride-Event-Id': newId,
        'X-HookStride-Signature': 't=1734288600,v1=9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c',
        'X-HookStride-Test': 'true',
      },
      payload: parsedPayload,
    };

    if (httpCode >= 500) setEndpoints(prev => prev.map(ep => ep.id === dest.id ? { ...ep, status: 'Degraded', circuitState: 'Open' } : ep));
    setEvents((prev) => [dispatched, ...prev]);
    recordAccepted();
    setSelectedEventId(isSandboxEnv ? newId.replace('evt_01', 'evt_test_') : newId);
    triggerToast(
      `Test Event Dispatched (${httpCode})`,
      `Simulated ${testEventType} for ${dest.name} and opened in Event Inspector; no network delivery.`
    );
  };

  const handleReplayEvent = (eventId) => {
    if (!isSandboxEnv) { triggerToast('Delivery unavailable', 'No live delivery service is connected.'); return; }
    const event = events.find(ev => ev.id === eventId || ev.id.replace('evt_01', 'evt_test_') === eventId);
    if (!event || !canReplay(event, endpoints)) { triggerToast('Replay unavailable', 'The destination must be active and healthy.'); return; }
    setEvents(prev => recoverPreviewEvents(prev, endpoints, 'manual', Date.now(), event.id));
    triggerToast('Replay simulated', 'Recorded a simulated delivery attempt.');
  };

  const handleBulkReplay = () => {
    if (!replayAccess.bulk) { triggerToast('Upgrade required', 'Bulk replay is available on Flex and Team.'); return; }
    if (!isSandboxEnv) { triggerToast('Delivery unavailable', 'No live delivery service is connected.'); return; }
    setEvents(prev => recoverPreviewEvents(prev, endpoints, 'bulk', Date.now()));
    triggerToast('Bulk replay simulated', 'Eligible events were replayed to healthy destinations.');
  };

  const handleSimulateRecovery = epId => {
    if (!isSandboxEnv) return;
    const recovered = endpoints.map(ep => ep.id === epId ? { ...ep, status: 'Active', circuitState: 'Closed' } : ep);
    setEndpoints(recovered);
    if (replayAccess.automatic) {
      setEvents(prev => recoverPreviewEvents(prev, recovered, 'on-recovery', Date.now(), epId));
    }
    triggerToast('Recovery simulated', 'Endpoint is healthy. Eligible auto-replay events have been processed.');
  };

  const [liveDestinationBusy,setLiveDestinationBusy]=useState(false);
  const destinationWriteRef=useRef(false);
  const canDestination=action=>!live||(!liveDestinationBusy&&!liveResources.loading&&liveResources.destinationCapabilities?.[action]===true);
  async function mutateDestination(action,payload){
    if(!live||destinationWriteRef.current||!activeProjectId)throw Error('Operation unavailable.');
    destinationWriteRef.current=true;setLiveDestinationBusy(true);
    try{const result=await liveRequest('/api/dashboard/live',{method:'POST',body:JSON.stringify({destination_action:action,project_id:activeProjectId,...payload})});if(activeScopeRef.current!==scope)throw Error('Project selection changed. The backend accepted the operation.');liveResources.refresh();return result;}finally{destinationWriteRef.current=false;setLiveDestinationBusy(false);}
  }
  const handleToggleEndpoint = async (epId) => {
    const endpoint = endpoints.find(ep => ep.id === epId);
    if (!endpoint) return;
    const nextStatus = endpoint.status === 'Paused' ? 'Active' : 'Paused';
    if(live){if(!canDestination('edit'))return;try{await mutateDestination('status',{destination_id:epId,is_active:nextStatus==='Active'});triggerToast('Destination '+nextStatus,'Destination updated.');}catch(e){triggerToast('Update failed',e.message);}return;}
    const nextEndpoints = endpoints.map(ep => ep.id === epId ? { ...ep, status: nextStatus, circuitState: nextStatus === 'Active' ? 'Closed' : 'Open' } : ep);
    setEndpoints(nextEndpoints);
    if (isSandboxEnv && nextStatus === 'Active' && replayAccess.automatic) setEvents(prev => recoverPreviewEvents(prev, nextEndpoints, 'on-recovery', Date.now(), epId));
    triggerToast(`Destination ${nextStatus}`, `${endpoint.name} is now ${nextStatus.toLowerCase()} for new deliveries.`);
  };

  const handleUpdateEndpointAutoReplay = async (epId, patch) => {
    if(live){const ep=endpoints.find(x=>x.id===epId);if(!canDestination('edit')||!ep?.autoReplayAvailable||Object.keys(patch).join(',')!=='enabled')return;try{await mutateDestination('auto_replay',{destination_id:epId,auto_replay_enabled:patch.enabled});triggerToast('Auto-Replay Updated','Destination updated.');}catch(e){triggerToast('Update failed',e.message);}return;}
    if (!replayAccess.automatic) { triggerToast('Upgrade required', 'Automatic replay is available on Flex and Team.'); return; }
    setEndpoints((prev) =>
      prev.map((ep) => {
        if (ep.id !== epId) return ep;
        const nextAuto = {
          enabled: true,
          mode: 'on-recovery',
          maxAttempts: 5,
          windowHours: 24,
          ...(ep.autoReplay || {}),
          ...patch,
        };
        return { ...ep, autoReplay: nextAuto };
      })
    );
  };

  const handleRotateEndpointSecret = async (epId) => {
    if(live){if(!canDestination('rotate'))return;try{const result=await mutateDestination('rotate',{destination_id:epId});if(typeof result?.signing_secret==='string'){setLiveSecrets(prev=>({...prev,[activeProjectId]:{...prev[activeProjectId],[epId]:result.signing_secret}}));setRevealedSecrets(prev=>({...prev,[epId]:true}));}}catch(e){triggerToast('Rotation failed',e.message);}return;}
    const freshSecret = generatePreviewSigningSecret();
    setEndpoints((prev) =>
      prev.map((ep) => (ep.id === epId ? { ...ep, secret: freshSecret } : ep))
    );
    setRevealedSecrets((prev) => ({ ...prev, [epId]: true }));
    triggerToast('Signing Secret Rotated', 'New local signing credential generated.');
  };

  const handleCreateDestination = async (e) => {
    e.preventDefault();
    if (!newDestName.trim() || !newDestUrl.trim()) return;
    try { const url = new URL(newDestUrl.trim()); if (url.protocol !== 'https:' || url.username || url.password) throw Error(); } catch { triggerToast('Invalid receiver URL', 'Enter an HTTPS URL without embedded credentials.'); return; }
    if(live){if(!canDestination('create'))return;try{const result=await mutateDestination('create',{name:newDestName.trim(),url:newDestUrl.trim()});if(typeof result?.signing_secret==='string'&&result.destination?.id){setLiveSecrets(prev=>({...prev,[activeProjectId]:{...prev[activeProjectId],[result.destination.id]:result.signing_secret}}));setRevealedSecrets(prev=>({...prev,[result.destination.id]:true}));}setNewDestName('');setNewDestUrl('');setShowAddDestModal(false);triggerToast('Destination Registered','Destination created.');}catch(e){triggerToast('Destination creation failed',e.message);}return;}
    if (endpoints.length >= currentPlan.destinationLimit) {
      triggerToast(
        'Destination Limit Reached',
        `Your ${currentPlan.name} plan allows up to ${currentPlan.destinationLimit} destinations.`
      );
      return;
    }
    const created = {
      id: `ep_${crypto.randomUUID()}`,
      name: newDestName.trim(),
      url: newDestUrl.trim(),
      status: 'Active',
      successRate: 0,
      avgLatency: 0,
      rateLimit: '60 req/s',
      concurrency: '2 / 12 permits',
      circuitState: 'Closed',
      queueDepth: 0,
      oldestPending: '0ms',
      secret: generatePreviewSigningSecret(),
      events24h: 0,
      lastDelivery: 'Never',
      subscribedTypes: ['*'],
      autoReplay: {
        enabled: replayAccess.automatic && newDestAutoReplayEnabled,
        mode: newDestAutoReplayMode,
        maxAttempts: Number(newDestAutoReplayMaxAttempts) || 5,
        windowHours: 24,
      },
    };
    setEndpoints((prev) => [...prev, created]);
    setNewDestName('');
    setNewDestUrl('');
    setShowAddDestModal(false);
    triggerToast(
      'Destination Registered',
      `"${created.name}" provisioned (${
        created.autoReplay.enabled ? 'Auto-Replay enabled' : 'Manual Replay only'
      }).`
    );
  };

  const handleCreateProject = async (e) => {
    e.preventDefault();
    if (!newProjectName.trim() || projectSaving) return;
    if (live) {
      if (!canCreateLive) return;
      setProjectSaving(true);
      try {
        const created = await liveRequest('/api/dashboard/live', { method: 'POST', body: JSON.stringify({account_id: liveMembership.account_id, name: newProjectName.trim()}) });
        setActiveProjectId(created.id); setShowCreateProjectModal(false); setNewProjectName('');
        liveInventory.refresh(); triggerToast('Project created', 'Project created on the backend.');
      } catch (error) { triggerToast('Project creation failed', error.message); }
      finally { setProjectSaving(false); }
      return;
    }
    if (!slugSafe(newProjectName)) { triggerToast('Invalid Project Name', 'Use at least one letter or number.'); return; }
    if (projects.length >= currentPlan.projectLimit) {
      triggerToast(
        'Project Limit Reached',
        `Your ${currentPlan.name} plan supports up to ${currentPlan.projectLimit} projects.`
      );
      return;
    }
    const slug = newProjectName.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    if (projects.some(p => p.slug === slug)) { triggerToast('Project already exists', 'Choose a unique project name in this environment.'); return; }
    const created = {
      id: `proj_${crypto.randomUUID()}`,
      name: newProjectName.trim(),
      slug,
      environment: activeEnvironment,
      engineProvisioned: isSandboxEnv,
      syncedAt: isSandboxEnv ? 'just now' : 'Not connected',
      eventsThisPeriod: 0,
      destinationsCount: 0,
      sourcesCount: 0,
      activeKeysCount: 0,
    };
    setProjects((prev) => [...prev, created]);
    setActiveProjectId(created.id);
    setNewProjectName('');
    setShowCreateProjectModal(false);
    triggerToast(
      'Project Provisioned',
      `"${created.name}" created in ${activeEnvironment}.`
    );
  };

  const clearProjectConfiguration = projectId => {
    clearTestPayload(projectId); clearTransformInput(projectId); clearTransformEnvelope(projectId); clearTransformTopic(projectId); clearPortalSubscriptions(projectId); clearPortalUrl(projectId); clearPortalTestReceipt(projectId); clearStreamActive(projectId); clearTestSource(projectId); clearTestEventType(projectId); clearTestStatus(projectId); clearTestDestination(projectId); clearAlertChannels(projectId);
  };

  const handleConfirmDeleteProject = async (e) => {
    e.preventDefault();
    if (!projectToDelete || projectSaving) return;
    if (live) {
      if (liveInventory.capabilities?.deletion !== true || projectToDelete.role !== 'owner' || deleteConfirmSlug !== projectToDelete.name) return;
      setProjectSaving(true);
      try {
        await liveRequest('/api/dashboard/live', {method: 'DELETE', body: JSON.stringify({project_id: projectToDelete.id, confirmation_name: deleteConfirmSlug})});
        setProjectToDelete(null); setDeleteConfirmSlug(''); setActiveProjectId('');
        liveInventory.refresh(); triggerToast('Project deleted', 'The backend confirmed deletion.');
      } catch (error) { triggerToast('Project deletion failed', error.message); }
      finally { setProjectSaving(false); }
      return;
    }
    if (deleteConfirmSlug.trim() !== projectToDelete.slug) {
      triggerToast('Slug Mismatch', `Type "${projectToDelete.slug}" exactly to confirm deletion.`);
      return;
    }
    if (!isSandboxEnv) {
      try {
        await hookstrideApi.deleteProject(projectToDelete.id);
      } catch {
        // Proceed with local state removal when backend route is unavailable
      }
    }
    const remaining = projects.filter((p) => p.id !== projectToDelete.id);
    clearSources(projectToDelete.id);
    clearEndpoints(projectToDelete.id);
    clearConnections(projectToDelete.id);
    clearIssues(projectToDelete.id);
    clearEvents(projectToDelete.id);
    clearApiKeys(projectToDelete.id);
    clearProjectConfiguration(projectToDelete.id);
    setProjects(remaining);
    if (activeProjectId === projectToDelete.id) {
      setActiveProjectId(remaining[0]?.id || '');
    }
    triggerToast(
      'Project Deleted',
      `"${projectToDelete.name}" and its isolated delivery routes were permanently removed.`
    );
    setProjectToDelete(null);
    setDeleteConfirmSlug('');
  };

  const handleProbeEndpointReadiness = async (endpointPath) => {
    setProbingRoute(true);
    try {
      const target = endpointPath.replace('{projectId}', activeProject?.id || 'proj_none');
      await hookstrideApi.request(target);
      triggerToast('Endpoint Active', `${target} responded cleanly and is ready for live traffic.`);
    } catch (err) {
      triggerToast(
        'Awaiting Backend Merge',
        `${endpointPath} returned ${err.status || 'Not Found'}. UI contract is ready once merged.`
      );
    } finally {
      setProbingRoute(false);
    }
  };

  const handleExportLogs = () => {
    if(live)return;
    const blob = new Blob([JSON.stringify(filteredEvents, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `hookstride-logs-${activeProject?.slug || 'workspace'}.json`;
    link.click();
    URL.revokeObjectURL(url);
    triggerToast('Logs Exported', `Exported ${filteredEvents.length} filtered log records as JSON.`);
  };

  const handleCreateSource = (e) => {
    e.preventDefault();
    if(live)return;
    if (!newSourceName.trim()) return;
    const verifications = {
      Stripe: 'Stripe-Signature (Raw HMAC-SHA256)',
      Paystack: 'x-paystack-signature (HMAC-SHA512)',
      GitHub: 'X-Hub-Signature-256',
      Shopify: 'X-Shopify-Hmac-Sha256',
      Resend: 'svix-signature (HMAC-SHA256)',
      'Custom HMAC': 'X-HookStride-Signature (HMAC-SHA256)',
    };
    const slug = newSourceName
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '_');
    const id = `src_${slug}_${crypto.randomUUID()}`;
    const created = {
      id,
      name: newSourceName.trim(),
      provider: newSourceProvider,
      ingestUrl: `https://in.hookstride.example/src/${id}`,
      verification: verifications[newSourceProvider] || 'HMAC-SHA256',
      deduplication: true,
      accepted24h: 0,
      connectedDestinations: 0,
      status: 'Active',
    };
    setSources((prev) => [created, ...prev]);
    setNewSourceName('');
    setShowAddSourceModal(false);
    setSourcePage(1);
    triggerToast('Inbound Source Created', `Dedicated ingestion URL provisioned for "${created.name}".`);
  };

  const [liveSourceBusy,setLiveSourceBusy]=useState(false);
  const sourceWriteRef=useRef(false);
  const canRenameSource=!live||(!liveSourceBusy&&!liveResources.loading&&liveResources.sourceCapabilities?.renameSource===true);
  async function renameLiveSource(id,name){
    if(!live||sourceWriteRef.current||!activeProjectId||!canRenameSource)throw Error('Operation unavailable.');
    sourceWriteRef.current=true;setLiveSourceBusy(true);
    try{
      const result=await liveRequest('/api/dashboard/live',{method:'POST',body:JSON.stringify({ingress_action:'rename_source',project_id:activeProjectId,source_id:id,name})});
      if(result?.id!==id||result?.name!==name)throw Error('Invalid source response. Refresh before retrying.');
      if(activeScopeRef.current!==scope)throw Error('Project selection changed. The backend accepted the operation.');
      liveResources.refresh();
    }finally{sourceWriteRef.current=false;setLiveSourceBusy(false);}
  }

  const saveResourceEdit = async (kind, id, values) => {
    const name = values.name.trim();
    if (!name) return;
    if(live){
      if(kind==='source'){
        if(!canRenameSource)return;
        try{await renameLiveSource(id,name);setResourceEdit(null);triggerToast('Configuration saved','Source updated.');}catch(e){triggerToast('Update failed',e.message);}
        return;
      }
      if(kind!=='destination'||!canDestination('edit'))return;try{await mutateDestination('edit',{destination_id:id,name,url:values.url.trim()});setResourceEdit(null);triggerToast('Configuration saved','Destination updated.');}catch(e){triggerToast('Update failed',e.message);}return;
    }
    if (kind === 'source') {
      setSources(prev => prev.map(item => item.id === id ? { ...item, name, deduplication: values.deduplication } : item));
      setConnections(prev => prev.map(c => c.sourceId === id ? { ...c, sourceName: name } : c));
    } else {
      setEndpoints(prev => prev.map(item => item.id === id ? { ...item, name, url: values.url.trim() } : item));
      setConnections(prev => prev.map(c => c.destinationId === id ? { ...c, destinationName: name } : c));
    }
    setResourceEdit(null);
    triggerToast('Configuration saved', 'Changes apply to this project and environment only.');
  };

  const confirmResourceDeletion = async () => {
    if (!resourceDelete) return;
    const { kind, item } = resourceDelete;
    if(live){if(kind!=='destination'||!canDestination('remove'))return;try{await mutateDestination('delete',{destination_id:item.id,confirmation_name:item.name});setResourceDelete(null);setLiveSecrets(prev=>{const next={...prev[activeProjectId]};delete next[item.id];return {...prev,[activeProjectId]:next};});triggerToast('Configuration deleted','Destination deleted.');}catch(e){triggerToast('Deletion failed',e.message);}return;}
    if (kind === 'source') {
      setSources(prev => prev.filter(src => src.id !== item.id));
      setConnections(prev => prev.filter(c => c.sourceId !== item.id));
    } else {
      setEndpoints(prev => prev.filter(ep => ep.id !== item.id));
      setConnections(prev => prev.filter(c => c.destinationId !== item.id));
      setRevealedSecrets(prev => { const next = {...prev}; delete next[item.id]; return next; });
    }
    setResourceDelete(null);
    triggerToast('Configuration deleted', 'Connected routes were removed. Historical delivery records are retained.');
  };

  const handlePopulateScaleSources = () => {
    if (!isSandboxEnv) return;
    const generatedIds = new Set(sources.filter(src => src.generatedPreview === true).map(src => src.id));
    if (generatedIds.size) {
      setSources(prev => prev.filter(src => !generatedIds.has(src.id)));
      setConnections(prev => prev.filter(c => !generatedIds.has(c.sourceId)));
      setSourcePage(1);
      triggerToast('Sample Sources Removed', 'Your configured sources and their connections were preserved.');
      return;
    }
    const providers = [
      { provider: 'Stripe', ver: 'Stripe-Signature (Raw HMAC-SHA256)' },
      { provider: 'Shopify', ver: 'X-Shopify-Hmac-Sha256' },
      { provider: 'GitHub', ver: 'X-Hub-Signature-256' },
      { provider: 'Paystack', ver: 'x-paystack-signature (HMAC-SHA512)' },
      { provider: 'Resend', ver: 'svix-signature (HMAC-SHA256)' },
      { provider: 'Custom HMAC', ver: 'X-HookStride-Signature (HMAC-SHA256)' },
    ];
    const tenants = [
      'EU Merchant',
      'NG Checkout',
      'US Enterprise',
      'UK Storefront',
      'APAC Partner',
      'Mobile SDK',
      'ERP Sync',
      'Partner Portal',
    ];
    const generated = Array.from({ length: 104 }, (_, idx) => {
      const p = providers[idx % providers.length];
      const t = tenants[idx % tenants.length];
      const num = String(idx + 5).padStart(3, '0');
      const id = `src_demo_${crypto.randomUUID()}`;
      return {
        id,
        name: `${p.provider} — ${t} #${num}`,
        provider: p.provider,
        ingestUrl: `https://in.hookstride.example/src/${id}`,
        verification: p.ver,
        deduplication: true,
        accepted24h: Math.floor(400 + Math.random() * 28000),
        connectedDestinations: 0,
        generatedPreview: true,
        status: idx % 19 === 0 ? 'Paused' : 'Active',
      };
    });
    setSources((prev) => [...prev, ...generated]);
    setSourcePage(1);
    triggerToast(
      '104 Sample Sources Added',
      'Simulated 100+ multi-provider sources with instant search, provider pills, and pagination.'
    );
  };

  // ============================================================================
  // NAVIGATION & TELEMETRY COMPUTATION
  // ============================================================================
  const navSections = [
    {
      label: 'Observability & Delivery',
      items: [
        { id: 'overview', label: 'Overview', icon: Activity },
        { id: 'logs', label: 'Delivery Inspector', icon: Search, badge: `${events.length}` },
        {
          id: 'dlq',
          label: 'DLQ & Auto-Replay',
          icon: AlertTriangle,
          badge: dlqEvents.length > 0 ? `${dlqEvents.length}` : null,
        },
        { id: 'test-studio', label: 'Test Webhook Studio', icon: Terminal },
      ],
    },
    {
      label: 'Routing & Endpoints',
      items: [
        { id: 'sources', label: 'Inbound Sources', icon: Radio, badge: `${sources.length}` },
        { id: 'destinations', label: 'Destinations', icon: Webhook },
        { id: 'routing', label: 'Routing & Transforms', icon: GitBranch },
        {
          id: 'portal',
          label: 'Customer Portal',
          icon: Layers,
          badge: activeEnvironment === 'Production' ? 'N/A' : null,
        },
      ],
    },
    {
      label: 'Operations & Support',
      items: [
        {
          id: 'alerts',
          label: 'Alerts & Issues',
          icon: Bell,
          badge: `${issues.filter((i) => !i.muted).length}`,
        },
        { id: 'support', label: 'Support & Docs', icon: LifeBuoy },
      ],
    },
    {
      label: 'Administration',
      items: [
        { id: 'projects', label: 'Projects', icon: FolderKanban, badge: `${projects.length}` },
        { id: 'workspace', label: 'Workspace & Team', icon: Building2 },
        { id: 'security', label: 'API Keys & Security', icon: Key },
        { id: 'billing', label: 'Billing & Quota', icon: CreditCard },
        { id: 'account', label: 'Account Settings', icon: UserCog },
      ],
    },
  ];

  const pageTitles = {
    overview: 'Delivery Overview & Telemetry',
    logs: 'Delivery Inspector',
    dlq: 'Dead Letter Queue & Auto-Replay Recovery',
    'test-studio': 'Interactive Test Webhook Studio',
    sources: 'Inbound Webhook Sources',
    destinations: 'Outbound Destinations & Auto-Replay Policies',
    routing: 'Conditional Routing & Payload Transforms',
    portal: 'Customer-Facing Webhook Portal',
    alerts: 'Failure Alerts & Notification Channels',
    support: 'AI Troubleshooting & Support Tickets',
    projects: 'Project Management & Provisioning',
    workspace: 'Workspace Settings & Collaborators',
    security: 'Scoped API Keys, MFA & Platform Security',
    billing: 'Billing, Prepaid Credits & Plan Quota',
    account: 'Personal Account, Email & Deletion',
  };

  const trafficSeries = useMemo(() => live ? (liveResources.overview?.metrics?.trend?.buckets||[]).map(b=>({label:new Date(b.start).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}),delivered:b.delivered,retried:0,failed:b.failed})) : buildTrafficSeries(events,timeWindow,Date.now()), [timeWindow,events,live,liveResources.overview]);

  const maxTrafficVal = Math.max(...trafficSeries.map((d) => d.delivered + d.retried + d.failed), 1);

  const workspaceWideNavs = new Set(['projects', 'workspace', 'billing', 'support', 'account']);
  const showNoProjectEmptyState = !hasProjects && !workspaceWideNavs.has(activeNav) && !(activeNav === 'portal' && !isSandboxEnv);

  // Full-screen terminal confirmation if user permanently deleted their account
  if (accountDeletedScreen) {
    return (
      <div data-dashboard-preview className="hs-dashboard min-h-screen bg-[#09090b] text-zinc-100 flex items-center justify-center p-6 font-sans">
        <div className="max-w-md w-full rounded-2xl bg-[#111113] border border-zinc-800 p-8 text-center space-y-5">
          <div className="w-12 h-12 rounded-2xl bg-rose-500/15 border border-rose-500/30 flex items-center justify-center mx-auto text-rose-400">
            <LogOut className="w-6 h-6" />
          </div>
          <div className="space-y-2">
            <span className="px-2.5 py-0.5 rounded-full bg-zinc-900 border border-zinc-800 font-mono text-[11px] text-zinc-400">
              Account Terminated
            </span>
            <h1 className="text-lg font-semibold text-zinc-100">
              Preview account deleted
            </h1>
            <p className="text-xs text-zinc-400 leading-relaxed">
              The account settings and owned project configurations have been removed from this environment's local preview. The other environment has not been changed.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              setUserAccount(isSandboxEnv ? INITIAL_USER_ACCOUNT : { id: 'preview_account', fullName: 'Preview account', email: 'preview@example.invalid', pendingEmail: '', authProvider: 'Not connected', createdAt: '—', activeSessions: [] });
              setProfileNameInput(isSandboxEnv ? INITIAL_USER_ACCOUNT.fullName : 'Preview account');
              setDeleteAccountConfirmText('');
              setAccountDeletedScreen(false);
              setActiveNav('overview');
            }}
            className="w-full py-2.5 rounded-xl bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-mono text-zinc-200 cursor-pointer"
          >
            Start New Preview Session
          </button>
          <button type="button" className="w-full py-2.5 rounded-xl border border-zinc-800 text-xs text-zinc-300" onClick={() => {setActiveNav('overview');setActiveEnvironment(isSandboxEnv?'Production':'Testing');}}>Switch to {isSandboxEnv?'Production':'Testing'}</button>
        </div>
      </div>
    );
  }

  return (
    <div data-dashboard-preview className="hs-dashboard min-h-screen lg:h-screen lg:overflow-hidden bg-[#09090b] text-zinc-100 flex flex-col lg:flex-row font-sans selection:bg-indigo-500/30 selection:text-indigo-200">
      {/* MODULAR LEFT SIDEBAR */}
      <DashboardSidebar
        currentPlan={currentPlan}
        effectiveQuotaLimit={effectiveQuotaLimit}
        accountUsage={accountUsage}
        projects={projectInventory}
        activeProjectId={activeProjectId}
        onSelectProject={setActiveProjectId}
        activeEnvironment={activeEnvironment}
        onSelectEnvironment={(nextEnv) => {
          setSelectedEventId(null);
          setRevealedSecrets({});
          setActiveEnvironment(nextEnv);
          
        }}
        navSections={live ? navSections.map(group => ({...group,items:group.items.map(item=>({...item,badge:item.id==='projects'?String(projects.length):item.id==='logs'&&liveResources.eventCount!==null?String(liveResources.eventCount):item.id==='sources'&&!liveResources.loading&&!liveResources.failed?String(sources.length):null}))})) : navSections}
        live={live}
        allowance={allowance}
        activeNav={activeNav}
        onSelectNav={setActiveNav}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
        userAccount={userAccount}
      />

      {/* ===================================================================== */}
      {/* MAIN CONTENT SHELL (Independent Scroll Viewport)                      */}
      {/* ===================================================================== */}
      <div className="flex-1 flex flex-col min-w-0 lg:h-screen lg:overflow-y-auto overscroll-contain">
        {/* Top Bar */}
        <header className="h-14 px-3 sm:px-6 border-b border-zinc-800/90 bg-[#09090b]/95 backdrop-blur sticky top-0 z-20 shrink-0 flex items-center justify-between gap-2 sm:gap-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              className="lg:hidden p-2 rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-zinc-200 cursor-pointer shrink-0"
              aria-label="Open navigation menu"
            >
              <Menu className="w-4 h-4" />
            </button>

            <h1 className="text-sm sm:text-base font-semibold tracking-tight text-zinc-100 truncate">
              {pageTitles[activeNav]}
            </h1>
            {activeProject ? (
              <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-zinc-900 border border-zinc-800 text-zinc-400 shrink-0">
                {activeProject.slug}
              </span>
            ) : (
              <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-amber-500/10 border border-amber-500/25 text-amber-300 shrink-0">
                no-project
              </span>
            )}
          </div>

          <div className="flex items-center gap-2 sm:gap-2.5 shrink-0">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              className={`lg:hidden inline-flex items-center gap-1.5 px-2 py-1 rounded-md text-[11px] font-mono border cursor-pointer ${
                activeEnvironment === 'Production'
                  ? 'bg-emerald-500/12 text-emerald-300 border-emerald-500/25'
                  : 'bg-amber-500/12 text-amber-300 border-amber-500/25'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  activeEnvironment === 'Production' ? 'bg-emerald-400' : 'bg-amber-400'
                }`}
              />
              {activeEnvironment === 'Production' ? 'Prod' : 'Test'}
            </button>

            <button
              onClick={() => setActiveNav('logs')}
              className="hidden md:flex items-center gap-2 px-3 py-1.5 rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-xs text-zinc-400 transition-colors cursor-pointer"
            >
              <Search className="w-3.5 h-3.5 text-zinc-500" />
              <span>Search event logs...</span>
              <kbd className="text-[10px] font-mono px-1.5 py-0.2 bg-zinc-900 border border-zinc-700 rounded text-zinc-500">
                /
              </kbd>
            </button>

            <button
              onClick={() => setActiveNav('test-studio')}
              className="inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white shadow-sm shadow-indigo-500/20 transition-colors cursor-pointer"
            >
              <Send className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Send Test Event</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveNav('account')}
              className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-xs text-zinc-300 cursor-pointer"
              title="Account Settings"
            >
              <UserCog className="w-3.5 h-3.5 text-indigo-400" />
              <span className="max-w-[120px] truncate">{userAccount.email}</span>
            </button>
          </div>
        </header>

        {/* Toast Notification */}
        {toast && (
          <div className="fixed bottom-5 right-5 z-50 max-w-sm bg-[#141417] border border-zinc-700/90 shadow-2xl rounded-xl p-3.5 flex items-start gap-3">
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
            <div className="text-xs">
              <p className="font-semibold text-zinc-100">{toast.title}</p>
              <p className="text-zinc-400 mt-0.5 leading-relaxed">{toast.message}</p>
            </div>
            <button
              onClick={() => setToast(null)}
              className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* =================================================================== */}
        {/* MAIN VIEWPORT                                                       */}
        {/* =================================================================== */}
        <main className="flex-1 p-4 sm:p-6 max-w-7xl w-full mx-auto space-y-6">
          {live && (liveInventory.status !== 'ready' ? <div role="status" className="rounded-xl border border-zinc-800 p-5 text-sm text-zinc-300">{liveInventory.status === 'loading' ? 'Loading workspace and projects…' : <>{liveInventory.error} <button className="underline text-indigo-300" onClick={liveInventory.refresh}>Retry</button></>}</div> : null)}
          {(!live || liveInventory.status === 'ready') && <>
          {storageError && <p role="alert" className="p-3 rounded-xl border border-rose-500/30 text-rose-300 text-xs">Browser storage is unavailable. Recent changes may not survive a reload.</p>}
          {/* ZERO-PROJECT WORKSPACE EMPTY STATE */}
          {showNoProjectEmptyState && (
            <div className="rounded-2xl bg-[#111113] border border-zinc-800/90 p-8 sm:p-12 text-center max-w-2xl mx-auto my-8 space-y-5">
              <div className="w-12 h-12 rounded-2xl bg-indigo-500/15 border border-indigo-500/30 flex items-center justify-center mx-auto text-indigo-400">
                <FolderKanban className="w-6 h-6" />
              </div>
              <div className="space-y-2">
                <span className="px-2.5 py-0.5 rounded-full bg-zinc-900 border border-zinc-800 font-mono text-[11px] text-zinc-400">
                  Workspace Ready • 0 Active Projects
                </span>
                <h2 className="text-lg sm:text-xl font-semibold text-zinc-100">
                  Create your first project to start routing webhooks
                </h2>
                <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed max-w-lg mx-auto">
                  Projects isolate your inbound ingestion URLs, outbound destination endpoints, HMAC signing secrets, and searchable event logs.
                </p>
              </div>
              <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
                <button
                  type="button"
                  disabled={live && !canCreateLive}
                  onClick={() => setShowCreateProjectModal(true)}
                  className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white shadow-sm shadow-indigo-500/20 cursor-pointer"
                >
                  <Plus className="w-4 h-4" />
                  Create First Project
                </button>
                <button
                  type="button"
                  onClick={() => setActiveNav('projects')}
                  className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-xs text-zinc-300 cursor-pointer"
                >
                  Open Projects Settings
                </button>
              </div>
            </div>
          )}

          <fieldset className="contents" disabled={live && !['overview','projects','security','destinations','sources','logs','dlq','portal'].includes(activeNav)}>
          {/* 1. OVERVIEW VIEW */}
          {!showNoProjectEmptyState && activeNav === 'overview' && (
            <DeliveryOverviewSection
              dlqEvents={dlqEvents}
              timeWindow={timeWindow}
              setTimeWindow={setTimeWindow}
              trafficSeries={trafficSeries}
              maxTrafficVal={maxTrafficVal}
              endpoints={endpoints}
              events={envScopedEvents}
              liveStreamActive={live ? false : liveStreamActive}
              setLiveStreamActive={setLiveStreamActive}
              copiedId={copiedId}
              onCopySecret={copyToClipboard}
              onToggleEndpoint={handleToggleEndpoint}
              onOpenAddDestModal={() => { if (live) setActiveNav('destinations'); setShowAddDestModal(true); }}
              onSelectEvent={setSelectedEventId}
              onNavigate={setActiveNav}
              isSandboxEnv={isSandboxEnv}
              liveMetrics={live ? liveResources.overview?.metrics??null : undefined}
              canCreateDestination={canDestination('create')}
              canEditDestination={canDestination('edit')}
            />
          )}

          {/* 2. SEARCHABLE LOGS VIEW */}
          {!showNoProjectEmptyState && activeNav === 'logs' && (
            <SearchableLogsSection
              logQuery={logQuery}
              setLogQuery={setLogQuery}
              logSearchScope={logSearchScope}
              setLogSearchScope={setLogSearchScope}
              logStatusFilter={logStatusFilter}
              setLogStatusFilter={setLogStatusFilter}
              logHttpClassFilter={logHttpClassFilter}
              setLogHttpClassFilter={setLogHttpClassFilter}
              logSourceFilter={logSourceFilter}
              setLogSourceFilter={setLogSourceFilter}
              logDestinationFilter={logDestinationFilter}
              setLogDestinationFilter={setLogDestinationFilter}
              endpoints={endpoints}
              filteredEvents={filteredEvents}
              totalEventsCount={live ? liveResources.eventCount??'—' : envScopedEvents.length}
              historyDays={currentPlan.historyDays}
              onExportLogs={handleExportLogs}
              onSelectEvent={setSelectedEventId}
              onReplayEvent={handleReplayEvent}
              live={live}
            />
          )}

          {/* 3. DEAD LETTER QUEUE & AUTO-REPLAY RECOVERY VIEW */}
          {!showNoProjectEmptyState && activeNav === 'dlq' && (
            <div className="space-y-4">
              {/* Auto-Replay Policy Summary Bar */}
              <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-semibold text-zinc-100">
                      Dead Letter Queue & Outage Recovery ({dlqEvents.length})
                    </h2>
                    <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-mono text-[10px]">
                      Auto-Replay Active on {autoReplayEnabledCount}/{endpoints.length} Destinations
                    </span>
                  </div>
                  <p className="text-xs text-zinc-400">
                    Destinations with <strong>Auto-Replay</strong> enabled drain their DLQ automatically once healthy (zero duplicate credit charges). Opt-out endpoints remain parked here until you trigger manual replay.
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setActiveNav('destinations')}
                    className="px-3 py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs text-zinc-200 cursor-pointer"
                  >
                    Configure Policies
                  </button>
                  <button
                    type="button"
                    onClick={handleBulkReplay}
                    disabled={dlqEvents.length === 0 || !replayAccess.bulk || !isSandboxEnv}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    Bulk Replay All ({dlqEvents.length})
                  </button>
                </div>
              </div>

              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">State</th>
                      <th className="py-2.5 px-4">Event ID & Type</th>
                      <th className="py-2.5 px-4">Destination & Policy</th>
                      <th className="py-2.5 px-4">Failure Reason</th>
                      <th className="py-2.5 px-4 text-right">Recovery</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {dlqEvents.map((ev) => {
                      const ep = endpoints.find((d) => d.id === ev.destinationId);
                      const isAuto = replayAccess.automatic && !!ep?.autoReplay?.enabled;
                      return (
                        <tr
                          key={ev.id}
                          onClick={() => setSelectedEventId(ev.id)}
                          className="hover:bg-zinc-900/50 cursor-pointer"
                        >
                          <td className="py-3 px-4">
                            <StatusPill status={ev.status} />
                          </td>
                          <td className="py-3 px-4 font-mono">
                            <div className="text-zinc-100">{ev.id}</div>
                            <div className="text-indigo-300 text-[11px]">{ev.eventType}</div>
                          </td>
                          <td className="py-3 px-4">
                            <div className="text-zinc-200 font-medium">{ev.destinationName}</div>
                            <div className="mt-1">
                              <StatusPill
                                status={isAuto ? 'Auto-Replay ON' : 'Manual Only'}
                              />
                            </div>
                          </td>
                          <td className="py-3 px-4 text-zinc-400">
                            {ev.attempts[ev.attempts.length - 1]?.note}
                          </td>
                          <td className="py-3 px-4 text-right">
                            <button
                              type="button"
                              disabled={live}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleReplayEvent(ev.id);
                              }}
                              className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                            >
                              Replay Now
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                    {dlqEvents.length === 0 && (
                      <tr>
                        <td colSpan={5} className="py-12 text-center text-zinc-500">
                          {live ? (liveResources.loading ? 'Loading delivery history…' : liveResources.eventCount === null ? 'Delivery history unavailable.' : 'No failed or retrying events in the loaded history.') : 'Dead Letter Queue is empty — all accepted events have been delivered.'}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* 4. INTERACTIVE TEST WEBHOOK STUDIO VIEW */}
          {!showNoProjectEmptyState && activeNav === 'test-studio' && (
            <form
              onSubmit={handleDispatchTestWebhook}
              className="grid grid-cols-1 lg:grid-cols-3 gap-6 text-xs"
            >
              <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                <h2 className="text-sm font-semibold text-zinc-100">Delivery Parameters</h2>

                <div>
                  <label className="text-zinc-400 block mb-1">Target Destination</label>
                  {endpoints.length > 0 ? (
                    <select aria-label="Target Destination"
                      value={testDestId}
                      onChange={(e) => setTestDestId(e.target.value)}
                      className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                    >
                      {endpoints.map((ep) => (
                        <option key={ep.id} value={ep.id} disabled={ep.status === 'Paused'}>
                          {ep.name}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <div className="p-2.5 rounded-lg bg-[#09090b] border border-dashed border-zinc-800 text-zinc-400 flex items-center justify-between">
                      <span>No destinations configured</span>
                      <button
                        type="button"
                        disabled={!canDestination('create')}
                    onClick={() => setShowAddDestModal(true)}
                        className="text-indigo-400 hover:text-indigo-300 font-mono cursor-pointer"
                      >
                        + Add
                      </button>
                    </div>
                  )}
                </div>

                <div>
                  <label className="text-zinc-400 block mb-1">Originating Source</label>
                  <select
                    value={testSource}
                    onChange={(e) => setTestSource(e.target.value)}
                    className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                  >
                    <option value="Stripe">Stripe</option>
                    <option value="Paystack">Paystack</option>
                    <option value="GitHub">GitHub</option>
                    <option value="Resend">Resend</option>
                    <option value="Internal">Internal Outbound API</option>
                  </select>
                </div>

                <div>
                  <label className="text-zinc-400 block mb-1">Event Type</label>
                  <input aria-label="Event Type"
                    type="text"
                    value={testEventType}
                    onChange={(e) => setTestEventType(e.target.value)}
                    className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-indigo-300"
                  />
                </div>

                <div>
                  <label className="text-zinc-400 block mb-1">Simulated Receiver Response</label>
                  <select aria-label="Simulated Receiver Response"
                    value={testSimulateStatus}
                    onChange={(e) => setTestSimulateStatus(e.target.value)}
                    className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-200"
                  >
                    <option value="200">HTTP 200 OK (Delivered)</option>
                    <option value="429">HTTP 429 Too Many Requests (Retrying)</option>
                    <option value="503">HTTP 503 Service Unavailable (DLQ)</option>
                  </select>
                </div>

                <button
                  type="submit"
                  className="w-full py-2.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 font-medium text-white flex items-center justify-center gap-1.5 cursor-pointer"
                >
                  <Send className="w-3.5 h-3.5" />
                  Dispatch Signed Test Event
                </button>
              </div>

              <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-[11px] uppercase text-zinc-400">
                    JSON Event Payload
                  </span>
                  <span className="font-mono text-[11px] text-emerald-400">
                    Auto-signed with HMAC-SHA256
                  </span>
                </div>
                <textarea
                  rows={14}
                  value={testPayloadJson}
                  onChange={(e) => setTestPayloadJson(e.target.value)}
                  className="flex-1 w-full p-3.5 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-xs text-emerald-300 focus:outline-none focus:border-indigo-500/60"
                />
              </div>
            </form>
          )}

          {/* 5. INBOUND SOURCES & CONNECTIONS VIEW */}
          {!showNoProjectEmptyState && activeNav === 'sources' && (
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-semibold text-zinc-100">
                      Inbound Webhook Sources ({sources.length})
                    </h2>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Dedicated ingestion URLs with raw payload signature verification and deduplication
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={handlePopulateScaleSources}
                      disabled={!isSandboxEnv}
                      className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-mono text-zinc-300 cursor-pointer"
                    >
                      {sources.some(src => src.generatedPreview === true) ? 'Remove Sample Sources' : 'Add 104 Sample Sources'}
                    </button>
                    <button
                      type="button"
                      disabled={live}
                      onClick={() => setShowAddSourceModal(true)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      New Source
                    </button>
                  </div>
                </div>

                {/* Provider Filter Pills */}
                <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
                  {Object.entries(sourceProviderCounts).map(([prov, count]) => (
                    <button
                      key={prov}
                      type="button"
                      onClick={() => {
                        setSourceProviderFilter(prov);
                        setSourcePage(1);
                      }}
                      className={`px-2.5 py-1 rounded-lg text-xs font-mono shrink-0 border transition-colors cursor-pointer ${
                        sourceProviderFilter === prov
                          ? 'bg-indigo-600/20 text-indigo-200 border-indigo-500/40'
                          : 'bg-[#09090b] text-zinc-400 border-zinc-800 hover:text-zinc-200'
                      }`}
                    >
                      {prov} ({count})
                    </button>
                  ))}
                </div>

                {/* Search, Status, Sort & Compact Table/Grid Switcher */}
                <div className="flex flex-col md:flex-row gap-2.5">
                  <div className="relative flex-1">
                    <Search className="w-4 h-4 text-zinc-500 absolute left-3 top-2.5" />
                    <input
                      type="text"
                      value={sourceQuery}
                      onChange={(e) => {
                        setSourceQuery(e.target.value);
                        setSourcePage(1);
                      }}
                      placeholder="Filter sources by name, source ID (src_...), provider, or ingestion URL..."
                      className="w-full bg-[#09090b] border border-zinc-800 rounded-lg pl-9 pr-16 py-2 text-xs text-zinc-100 placeholder:text-zinc-500 focus:outline-none focus:border-indigo-500/70 font-mono"
                    />
                    {sourceQuery && (
                      <button
                        onClick={() => {
                          setSourceQuery('');
                          setSourcePage(1);
                        }}
                        className="absolute right-2.5 top-2 text-[11px] font-mono text-zinc-400 hover:text-zinc-200 px-1.5 py-0.5 rounded bg-zinc-900 cursor-pointer"
                      >
                        Clear
                      </button>
                    )}
                  </div>

                  <select
                    value={sourceStatusFilter}
                    onChange={(e) => {
                      setSourceStatusFilter(e.target.value);
                      setSourcePage(1);
                    }}
                    className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-2 text-xs text-zinc-300 cursor-pointer"
                  >
                    <option value="All">Status: All</option>
                    <option value="Active">Active</option>
                    <option value="Paused">Paused</option>
                  </select>

                  <select
                    value={sourceSortBy}
                    onChange={(e) => setSourceSortBy(e.target.value)}
                    className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-2 text-xs text-zinc-300 cursor-pointer"
                  >
                    <option value="volume">Sort: 24h Volume (High → Low)</option>
                    <option value="routes">Sort: Connected Routes</option>
                    <option value="name">Sort: Name (A → Z)</option>
                  </select>

                  <div className="flex items-center bg-[#09090b] p-1 rounded-lg border border-zinc-800 shrink-0">
                    <button
                      onClick={() => setSourceViewMode('table')}
                      className={`px-2.5 py-1 rounded text-xs font-mono cursor-pointer ${
                        sourceViewMode === 'table'
                          ? 'bg-zinc-800 text-zinc-100'
                          : 'text-zinc-500 hover:text-zinc-300'
                      }`}
                    >
                      Compact Table
                    </button>
                    <button
                      onClick={() => setSourceViewMode('grid')}
                      className={`px-2.5 py-1 rounded text-xs font-mono cursor-pointer ${
                        sourceViewMode === 'grid'
                          ? 'bg-zinc-800 text-zinc-100'
                          : 'text-zinc-500 hover:text-zinc-300'
                      }`}
                    >
                      Cards
                    </button>
                  </div>
                </div>
              </div>

              {sourceViewMode === 'table' ? (
                <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                      <thead>
                        <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                          <th className="py-2.5 px-4">Source & Provider</th>
                          <th className="py-2.5 px-4">Dedicated Ingestion URL</th>
                          <th className="py-2.5 px-4">Signature Auth</th>
                          <th className="py-2.5 px-4">24h Volume</th>
                          <th className="py-2.5 px-4">Status</th>
                          <th className="py-2.5 px-4 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-zinc-800/70 text-xs">
                        {paginatedSources.map((src) => (
                          <tr key={src.id} className="hover:bg-zinc-900/50">
                            <td className="py-2.5 px-4">
                              <div className="flex items-center gap-2">
                                <span className="font-medium text-zinc-100">
                                  <HighlightText text={src.name} query={sourceQuery} />
                                </span>
                                <span className="px-1.5 py-0.2 rounded bg-zinc-900 border border-zinc-800 font-mono text-[10px] text-indigo-300">
                                  {src.provider}
                                </span>
                              </div>
                              <div className="font-mono text-[10px] text-zinc-500 mt-0.5">
                                <HighlightText text={src.id} query={sourceQuery} /> •{' '}
                                {src.connectedDestinations} routes
                              </div>
                            </td>
                            <td className="py-2.5 px-4 font-mono text-[11px] text-zinc-300 max-w-[260px]">
                              <div className="flex items-center gap-2">
                                <span className="truncate">
                                  <HighlightText text={src.ingestUrl} query={sourceQuery} />
                                </span>
                                <button
                                  onClick={() => copyToClipboard(src.ingestUrl, src.id)}
                                  className="text-zinc-400 hover:text-zinc-200 shrink-0 cursor-pointer"
                                  title="Copy Ingestion URL"
                                >
                                  {copiedId === src.id ? (
                                    <Check className="w-3.5 h-3.5 text-emerald-400" />
                                  ) : (
                                    <Copy className="w-3.5 h-3.5" />
                                  )}
                                </button>
                              </div>
                            </td>
                            <td className="py-2.5 px-4 text-[11px] text-zinc-400">
                              {src.verification}
                            </td>
                            <td className="py-2.5 px-4 font-mono text-zinc-200">
                              {src.accepted24h.toLocaleString()}
                            </td>
                            <td className="py-2.5 px-4">
                              <StatusPill status={src.status} />
                            </td>
                            <td className="py-2.5 px-4 text-right">
                              <div className="flex justify-end gap-2">
                                <button type="button" disabled={live} onClick={() => setSources(prev => prev.map(item => item.id === src.id ? {...item,status:item.status === 'Active' ? 'Paused' : 'Active'} : item))} className="px-2.5 py-1 rounded bg-zinc-900 border border-zinc-800 text-xs text-zinc-200">{src.status === 'Active' ? 'Pause' : 'Resume'}</button>
                                <button type="button" disabled={!canRenameSource} aria-label={'Edit source '+src.name} onClick={() => setResourceEdit({kind:'source',item:src})} className="px-2.5 py-1 rounded bg-zinc-900 border border-zinc-800 text-xs text-zinc-200">Edit</button>
                                <button type="button" disabled={live} aria-label={'Delete source '+src.name} onClick={() => setResourceDelete({kind:'source',item:src})} className="px-2 py-1 rounded bg-zinc-900 border border-zinc-800 text-rose-300"><Trash2 className="w-3.5 h-3.5"/></button>
                              </div>
                            </td>
                          </tr>
                        ))}
                        {paginatedSources.length === 0 && (
                          <tr>
                            <td colSpan={6} className="py-10 text-center text-zinc-500">
                              No inbound sources registered in this environment yet.
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {paginatedSources.map((src) => (
                    <div
                      key={src.id}
                      className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-semibold text-zinc-100">
                              <HighlightText text={src.name} query={sourceQuery} />
                            </span>
                            <span className="px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-[11px] font-mono text-indigo-300">
                              {src.provider}
                            </span>
                          </div>
                          <p className="text-[11px] text-zinc-400 mt-1">{src.verification}</p>
                        </div>
                        <StatusPill status={src.status} />
                      </div>

                      <div className="flex items-center justify-between gap-2 p-2.5 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-zinc-300">
                        <span className="truncate">{src.ingestUrl}</span>
                        <button
                          onClick={() => copyToClipboard(src.ingestUrl, src.id)}
                          className="text-zinc-400 hover:text-zinc-200 shrink-0 cursor-pointer"
                        >
                          {copiedId === src.id ? (
                            <Check className="w-3.5 h-3.5 text-emerald-400" />
                          ) : (
                            <Copy className="w-3.5 h-3.5" />
                          )}
                        </button>
                      </div>

                      <div className="flex items-center justify-between text-[11px] font-mono text-zinc-500">
                        <span>24h Accepted: {src.accepted24h.toLocaleString()}</span>
                        <span>Routes: {src.connectedDestinations} destinations</span>
                        <span className="text-emerald-400">Dedup: {live&&src.deduplication==null?'—':src.deduplication ? 'ON' : 'OFF'}</span>
                      </div>
                      <div className="flex flex-wrap gap-2 text-xs"><button type="button" disabled={live} onClick={() => setSources(prev => prev.map(item => item.id === src.id ? {...item,status:item.status === 'Active' ? 'Paused' : 'Active'} : item))} className="px-2.5 py-1.5 rounded-lg border border-zinc-800">{src.status === 'Active' ? 'Pause' : 'Resume'}</button><button type="button" disabled={!canRenameSource} aria-label={'Edit source '+src.name} onClick={() => setResourceEdit({kind:'source',item:src})} className="px-2.5 py-1.5 rounded-lg border border-zinc-800">Edit</button><button type="button" disabled={live} aria-label={'Delete source '+src.name} onClick={() => setResourceDelete({kind:'source',item:src})} className="px-2.5 py-1.5 rounded-lg border border-zinc-800 text-rose-300">Delete</button></div>
                    </div>
                  ))}
                </div>
              )}

              {/* Pagination Footer */}
              <div className="px-4 py-3 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-400">
                <span>
                  Showing{' '}
                  <strong className="font-mono text-zinc-100">
                    {filteredSources.length === 0 ? 0 : (sourcePage - 1) * SOURCES_PER_PAGE + 1}–
                    {Math.min(sourcePage * SOURCES_PER_PAGE, filteredSources.length)}
                  </strong>{' '}
                  of <strong className="font-mono text-zinc-100">{filteredSources.length}</strong>{' '}
                  matching sources
                </span>

                <div className="flex items-center gap-1.5 font-mono">
                  <button
                    onClick={() => setSourcePage((p) => Math.max(1, p - 1))}
                    disabled={sourcePage <= 1}
                    className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 disabled:opacity-40 border border-zinc-800 text-zinc-200 cursor-pointer"
                  >
                    Prev
                  </button>
                  <span className="px-2.5 py-1 text-zinc-300">
                    Page {Math.min(sourcePage, totalSourcePages)} / {totalSourcePages}
                  </span>
                  <button
                    onClick={() => setSourcePage((p) => Math.min(totalSourcePages, p + 1))}
                    disabled={sourcePage >= totalSourcePages}
                    className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 disabled:opacity-40 border border-zinc-800 text-zinc-200 cursor-pointer"
                  >
                    Next
                  </button>
                </div>
              </div>

              <fieldset className="contents" disabled={live}><ConnectionsSection key={scope} sources={sources} destinations={endpoints} connections={connections} setConnections={setConnections} /></fieldset>
            </div>
          )}

          {/* 6. DESTINATIONS & OPTIONAL AUTO-REPLAY POLICY VIEW */}
          {!showNoProjectEmptyState && activeNav === 'destinations' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-xs text-zinc-400">
                    Using <strong className="text-zinc-100 font-mono">{endpoints.length}</strong> of{' '}
                    <span className="font-mono">{currentPlan.destinationLimit}</span> destinations on{' '}
                    {currentPlan.name} plan • Configure optional <strong>Auto-Replay</strong> per endpoint
                  </p>
                </div>
                <button
                  disabled={!canDestination('create')}
                    onClick={() => setShowAddDestModal(true)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Register Destination
                </button>
              </div>

              {endpoints.length === 0 && (
                <div className="p-10 rounded-xl bg-[#111113] border border-dashed border-zinc-800 text-center space-y-2.5">
                  <Webhook className="w-6 h-6 text-zinc-500 mx-auto" />
                  <h3 className="text-sm font-semibold text-zinc-200">
                    No outbound destinations yet
                  </h3>
                  <p className="text-xs text-zinc-400 max-w-md mx-auto">
                    Register an HTTPS receiver endpoint to generate an HMAC-SHA256 signing secret and customize auto-replay behavior.
                  </p>
                  <button
                    type="button"
                    disabled={!canDestination('create')}
                    onClick={() => setShowAddDestModal(true)}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer mt-1"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Register First Destination
                  </button>
                </div>
              )}

              <div className="space-y-3">
                {endpoints.map((ep) => {
                  const isRevealed = !!revealedSecrets[ep.id];
                  const autoPolicy = ((live || replayAccess.automatic) && ep.autoReplay) || {
                    enabled: false,
                    mode: 'on-recovery',
                    maxAttempts: 5,
                    windowHours: 24,
                  };
                  return (
                    <div
                      key={ep.id}
                      className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div>
                          <div className="flex items-center gap-2 flex-wrap">
                            <h3 className="text-sm font-semibold text-zinc-100">{ep.name}</h3>
                            <StatusPill status={ep.status} />
                            <StatusPill status={ep.circuitState} />
                            <StatusPill
                              status={autoPolicy.enabled ? 'Auto-Replay ON' : 'Manual Only'}
                            />
                          </div>
                          <p className="font-mono text-xs text-zinc-400 mt-1">{ep.url}</p>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          <button type="button" disabled={!canDestination('edit')} aria-label={'Edit destination '+ep.name} onClick={() => setResourceEdit({kind:'destination',item:ep})} className="px-2.5 py-1.5 rounded-lg border border-zinc-800 text-xs">Edit</button>
                          <button type="button" disabled={!canDestination('remove')} aria-label={'Delete destination '+ep.name} onClick={() => setResourceDelete({kind:'destination',item:ep})} className="px-2.5 py-1.5 rounded-lg border border-zinc-800 text-rose-300"><Trash2 className="w-3.5 h-3.5"/></button>
                          <button
                            disabled={ep.status === 'Paused' || !isSandboxEnv}
                            onClick={() => { setTestDestId(ep.id); setTestEventType('webhook.test'); setActiveNav('test-studio'); }}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer"
                          >
                            <Send className="w-3 h-3 text-indigo-400" />
                            Test
                          </button>
                          <button
                            disabled={!canDestination('edit')}
                            onClick={() => handleToggleEndpoint(ep.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer"
                          >
                            {ep.status === 'Paused' ? (
                              <>
                                <Play className="w-3 h-3 text-emerald-400" />
                                Resume
                              </>
                            ) : (
                              <>
                                <Pause className="w-3 h-3 text-amber-400" />
                                Pause
                              </>
                            )}
                          </button>
                        </div>
                      </div>

                      {isSandboxEnv && ep.status !== 'Paused' && (ep.status !== 'Active' || ep.circuitState !== 'Closed') && (
                        <button type="button" className="text-xs text-indigo-300 hover:text-indigo-100" onClick={() => handleSimulateRecovery(ep.id)}>Simulate Endpoint Recovery</button>
                      )}
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 pt-1 text-xs">
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Success / Latency
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {ep.successRate}% • {ep.avgLatency}ms
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Rate & Concurrency
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {ep.rateLimit} • {ep.concurrency}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Queue / Oldest Age
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {ep.queueDepth} queued • {ep.oldestPending}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800 flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                              HMAC Signing Secret
                            </span>
                            <span data-testid={live&&isRevealed&&ep.secret?'one-time-destination-secret':undefined} className="font-mono text-[11px] text-zinc-300 truncate block mt-0.5">
                              {isRevealed ? ep.secret : 'whsec_••••••••••••••••••••'}
                            </span>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              disabled={live&&!ep.secret}
                              onClick={() =>
                                {if(live&&revealedSecrets[ep.id])setLiveSecrets(prev=>{const next={...prev[activeProjectId]};delete next[ep.id];return {...prev,[activeProjectId]:next};});setRevealedSecrets((prev) => ({ ...prev, [ep.id]: !prev[ep.id] }));}
                              }
                              className="p-1 text-zinc-400 hover:text-zinc-200 cursor-pointer"
                              title="Toggle Secret Visibility"
                            >
                              {isRevealed ? (
                                <EyeOff className="w-3.5 h-3.5" />
                              ) : (
                                <Eye className="w-3.5 h-3.5" />
                              )}
                            </button>
                            <button
                              disabled={!canDestination('rotate')}
                              onClick={() => handleRotateEndpointSecret(ep.id)}
                              className="p-1 text-zinc-400 hover:text-amber-300 cursor-pointer"
                              title="Rotate Signing Secret"
                            >
                              <RefreshCw className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      </div>

                      {/* Optional Per-Destination Auto-Replay Policy Strip */}
                      <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3 text-xs">
                        <div className="flex items-center gap-2.5">
                          <button
                            type="button"
                            disabled={live ? !ep.autoReplayAvailable||!canDestination('edit') : !replayAccess.automatic}
                            onClick={() => {
                              const nextEnabled = !autoPolicy.enabled;
                              handleUpdateEndpointAutoReplay(ep.id, { enabled: nextEnabled });
                              if(live)return;
                              triggerToast(
                                nextEnabled ? 'Auto-Replay Enabled' : 'Auto-Replay Disabled',
                                nextEnabled
                                  ? `${ep.name} will automatically replay failed events without duplicate credit charges.`
                                  : `${ep.name} switched to Manual Replay only (failed events stay in DLQ).`
                              );
                            }}
                            className={`px-2.5 py-1 rounded-md font-mono text-[11px] border transition-colors cursor-pointer ${
                              autoPolicy.enabled
                                ? 'bg-indigo-600/20 text-indigo-200 border-indigo-500/40'
                                : 'bg-zinc-900 text-zinc-400 border-zinc-700 hover:text-zinc-200'
                            }`}
                          >
                            {!(live ? ep.autoReplayAvailable||autoPolicy.enabled : replayAccess.automatic) ? 'Auto-Replay: Flex / Team' : autoPolicy.enabled ? 'Auto-Replay: Enabled' : 'Auto-Replay: Off (Opt-in)'}
                          </button>
                          <span className="text-zinc-400">
                            {autoPolicy.enabled
                              ? 'Automatically drains DLQ with zero duplicate credit charges'
                              : 'Strict idempotency mode — failed events wait for manual replay'}
                          </span>
                        </div>

                        {autoPolicy.enabled && (
                          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                            <select
                              disabled={live}
                              value={autoPolicy.mode}
                              
                              onChange={(e) => {
                                handleUpdateEndpointAutoReplay(ep.id, { mode: e.target.value });
                                triggerToast(
                                  'Auto-Replay Trigger Updated',
                                  `Updated trigger strategy for ${ep.name}.`
                                );
                              }}
                              className="bg-[#111113] border border-zinc-800 rounded px-2 py-1 text-zinc-200 cursor-pointer"
                            >
                              {live&&<option value="">Trigger: —</option>}
                              <option value="on-recovery">Trigger: When Endpoint Recovers</option>
                              <option value="scheduled">Trigger: Scheduled Backoff Sweeps</option>
                            </select>

                            <select
                              disabled={live}
                              value={autoPolicy.maxAttempts}
                              onChange={(e) =>
                                handleUpdateEndpointAutoReplay(ep.id, {
                                  maxAttempts: Number(e.target.value),
                                })
                              }
                              className="bg-[#111113] border border-zinc-800 rounded px-2 py-1 text-zinc-300 cursor-pointer"
                            >
                              {live&&<option value="">Cap: —</option>}
                              <option value={3}>Cap: 3 replays</option>
                              <option value={5}>Cap: 5 replays</option>
                              <option value={10}>Cap: 10 replays</option>
                            </select>
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* 7. ROUTING & INTERACTIVE TRANSFORMATION STUDIO */}
          {!showNoProjectEmptyState && activeNav === 'routing' && (
            <div className="space-y-4">
              <ConnectionsSection key={'routing:'+scope} sources={sources} destinations={endpoints} connections={connections} setConnections={setConnections} />
              <RoutingPreview key={scope} sources={sources} destinations={endpoints} connections={connections} />

              <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center gap-3 text-xs">
                <div>
                  <label htmlFor="transform-contract-mode" className="text-zinc-400 mr-2">Contract Mode:</label>
                  <select id="transform-contract-mode"
                    value={transformEnvelopeMode}
                    onChange={(e) => setTransformEnvelopeMode(e.target.value)}
                    className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-zinc-100"
                  >
                    <option value="envelope">Normalized Envelope Mapping</option>
                    <option value="passthrough">Raw Payload Passthrough</option>
                  </select>
                </div>
                {transformEnvelopeMode === 'envelope' && (
                  <div className="flex items-center gap-2">
                    <label htmlFor="transform-mapped-topic" className="text-zinc-400">Mapped Topic:</label>
                    <input id="transform-mapped-topic"
                      type="text"
                      value={transformTopicRename}
                      onChange={(e) => setTransformTopicRename(e.target.value)}
                      className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 font-mono text-indigo-300"
                    />
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2">
                  <div className="text-xs font-mono uppercase text-zinc-400">
                    Editable Raw Input JSON
                  </div>
                  <textarea
                    rows={10}
                    value={transformInputJson}
                    onChange={(e) => setTransformInputJson(e.target.value)}
                    className="w-full p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-zinc-300 focus:outline-none focus:border-indigo-500/60"
                  />
                </div>
                <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2">
                  <div className="text-xs font-mono uppercase text-indigo-300">
                    Live Transformed Output Preview
                  </div>
                  <pre className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-emerald-300 overflow-x-auto h-[218px]">
                    {live?'—':transformedOutputPreview}
                  </pre>
                </div>
              </div>
            </div>
          )}

          {/* 8. INTERACTIVE CUSTOMER-FACING WEBHOOK PORTAL */}
          {!showNoProjectEmptyState && activeNav === 'portal' && (
            <div className="space-y-4">
              {activeEnvironment === 'Production' ? (
                <div className="rounded-2xl bg-[#111113] border border-amber-500/35 p-8 sm:p-10 text-center max-w-2xl mx-auto my-6 space-y-4">
                  <div className="w-12 h-12 rounded-2xl bg-amber-500/15 border border-amber-500/30 flex items-center justify-center mx-auto text-amber-300">
                    <Layers className="w-6 h-6" />
                  </div>
                  <div className="space-y-1.5">
                    <span className="px-2.5 py-0.5 rounded-full bg-amber-500/12 border border-amber-500/30 font-mono text-[11px] text-amber-300">
                      Unavailable in Production
                    </span>
                    <h3 className="text-base sm:text-lg font-semibold text-zinc-100">
                      Customer-Facing Webhook Portal is currently unavailable.
                    </h3>
                    <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed max-w-lg mx-auto">
                      White-label portal session currently unavailable. Switch to the Testing sandbox to preview the merchant portal
                    </p>
                  </div>
                  <div className="pt-2 flex flex-wrap items-center justify-center gap-3">
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedEventId(null);
                        setRevealedSecrets({});
                        setActiveEnvironment('Testing');
                        triggerToast(
                          'Switched to Testing',
                          'Customer Webhook Portal sandbox preview is now unlocked.'
                        );
                      }}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                    >
                      Switch to Testing Sandbox
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <FeaturePendingNotice
                    title="Embeddable White-Label Customer Webhook Portal"
                    endpointContract="POST /api/control/projects/{projectId}/portal-sessions"
                    description="Preview and test the white-label customer portal experience below. Programmatic portal session tokens will activate once the endpoint is merged."
                    onProbeEndpoint={() =>
                      handleProbeEndpointReadiness('/api/control/projects/{projectId}/portal-sessions')
                    }
                    probing={probingRoute}
                  />

                  <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 pb-3">
                      <div>
                        <span className="text-[11px] font-mono uppercase text-zinc-500">
                          Interactive White-Label Sandbox
                        </span>
                        <h3 className="text-sm font-semibold text-zinc-100">
                          Merchant Webhook Settings (Customer View)
                        </h3>
                      </div>
                      <button
                        onClick={() => {
                          if (!isSandboxEnv) return;
                          let url;
                          try { url = new URL(portalMerchantUrl); if(url.protocol !== 'https:' || url.username || url.password) throw Error(); } catch { triggerToast('Invalid merchant URL','Enter a valid HTTPS receiver URL.'); return; }
                          const eventType = Object.keys(portalSubscribedEvents).find(type => portalSubscribedEvents[type]);
                          if (!eventType) { triggerToast('No subscription','Select at least one event type before testing.'); return; }
                          setPortalTestReceipt({id:'portal_test_'+crypto.randomUUID(),eventType,receiver:url.toString(),timestamp:new Date().toISOString(),status:'Simulated'});
                          triggerToast('Customer test simulated','A local portal test receipt was recorded. No network delivery was attempted.');
                        }}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                      >
                        <Send className="w-3.5 h-3.5" />
                        Send Customer Test Event
                      </button>
                    </div>
                    {portalTestReceipt && <div role="status" className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 space-y-1 break-all"><p className="text-indigo-300 font-semibold">Last customer test · Simulated</p><p>{portalTestReceipt.eventType} · {portalTestReceipt.timestamp}</p><p className="font-mono text-zinc-400">{portalTestReceipt.receiver}</p><p className="text-zinc-500">{portalTestReceipt.id} — no network delivery</p></div>}

                    <div>
                      <label htmlFor="portal-merchant-url" className="text-zinc-400 block mb-1">Merchant Receiving URL</label>
                      <input id="portal-merchant-url"
                        type="url"
                        value={portalMerchantUrl}
                        onChange={(e) => setPortalMerchantUrl(e.target.value)}
                        className="w-full max-w-xl bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-200"
                      />
                    </div>

                    <div>
                      <span className="text-zinc-400 block mb-2">
                        Customer Event Type Subscriptions (Click to toggle)
                      </span>
                      <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2.5">
                        {Object.entries(portalSubscribedEvents).map(([evtType, enabled]) => (
                          <button
                            key={evtType}
                            type="button"
                            onClick={() =>
                              setPortalSubscribedEvents((prev) => ({
                                ...prev,
                                [evtType]: !prev[evtType],
                              }))
                            }
                            className={`p-3 rounded-lg border text-left transition-colors cursor-pointer ${
                              enabled
                                ? 'bg-indigo-500/12 border-indigo-500/40 text-zinc-100'
                                : 'bg-[#09090b] border-zinc-800 text-zinc-400'
                            }`}
                          >
                            <div className="flex items-center justify-between">
                              <span className="font-mono text-indigo-300">{evtType}</span>
                              <span className="text-[10px] font-mono">
                                {enabled ? 'Subscribed' : 'Off'}
                              </span>
                            </div>
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                </>
              )}
            </div>
          )}

          {/* 9. ALERTS & NOTIFICATION CHANNELS VIEW */}
          {!showNoProjectEmptyState && activeNav === 'alerts' && (
            <div className="space-y-6">
              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                  <div>
                    <h2 className="text-sm font-semibold text-zinc-100">
                      Active Delivery Failure Issues
                    </h2>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Automated incident grouping with recovery notifications when endpoints stabilize
                    </p>
                  </div>
                </div>
                <div className="divide-y divide-zinc-800/70">
                  {issues.map((iss) => (
                    <div
                      key={iss.id}
                      className="p-4 flex flex-wrap items-center justify-between gap-4 text-xs"
                    >
                      <div className="space-y-1">
                        <div className="flex items-center gap-2">
                          <StatusPill status={iss.status} />
                          <span className="font-semibold text-zinc-100">{iss.destinationName}</span>
                          <span className="font-mono text-zinc-500">• {iss.firstSeen}</span>
                        </div>
                        <p className="text-zinc-400">{iss.summary}</p>
                      </div>
                      <button
                        onClick={() => {
                          setIssues((prev) =>
                            prev.map((item) =>
                              item.id === iss.id ? { ...item, muted: !item.muted } : item
                            )
                          );
                          triggerToast('Issue Updated', `Toggled mute state for ${iss.destinationName}.`);
                        }}
                        className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-zinc-200 cursor-pointer"
                      >
                        {iss.muted ? 'Unmute Issue' : 'Mute Alerts'}
                      </button>
                    </div>
                  ))}
                  {issues.length === 0 && (
                    <div className="py-10 text-center text-xs text-zinc-500">
                      No active failure issues detected in this environment.
                    </div>
                  )}
                </div>
              </div>

              <AlertChannels key={scope} channels={alertChannels} setChannels={setAlertChannels} environment={activeEnvironment} plan={currentPlanId} />
            </div>
          )}

          {/* 10. SUPPORT & AI ASSISTANT VIEW */}
          {activeNav === 'support' && (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-indigo-400" />
                  <h2 className="text-sm font-semibold text-zinc-100">
                    HookStride AI Diagnostics Assistant
                  </h2>
                </div>
                <div className="p-3.5 rounded-lg bg-[#09090b] border border-zinc-800 text-xs text-zinc-300 leading-relaxed">
                  {supportReply}
                </div>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!supportPrompt.trim()) return;
                    setSupportReply(
                      `Diagnostic summary for "${supportPrompt}": Project "${
                        activeProject?.name || 'Workspace'
                      }" is running in ${activeEnvironment} mode with ${events.length} indexed events and ${autoReplayEnabledCount}/${endpoints.length} endpoints opted into Auto-Replay.`
                    );
                    setSupportPrompt('');
                  }}
                  className="flex gap-2"
                >
                  <input
                    type="text"
                    value={supportPrompt}
                    onChange={(e) => setSupportPrompt(e.target.value)}
                    placeholder="Ask about delivery errors, auto-replay policies, HMAC verification..."
                    className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                  />
                  <button
                    type="submit"
                    className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                  >
                    Ask AI
                  </button>
                </form>
              </div>

              <SupportTickets key={activeEnvironment} tickets={supportTickets} setTickets={setSupportTickets} projectId={activeProjectId} environment={activeEnvironment} />
            </div>
          )}

          {/* 11. PROJECTS MANAGEMENT VIEW (WITH DELETE & ZERO-PROJECT STATE) */}
          {activeNav === 'projects' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100">
                    Workspace Projects ({projects.length}{live ? '' : ' / ' + currentPlan.projectLimit})
                  </h2>
                  <p className="text-xs text-zinc-400 mt-0.5">
                    Manage projects with isolated policies, resources and retention.
                  </p>
                </div>
                <button
                  disabled={live && !canCreateLive}
                  onClick={() => setShowCreateProjectModal(true)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  New Project
                </button>
              </div>

              {projects.length === 0 ? (
                <div className="rounded-xl bg-[#111113] border border-dashed border-zinc-800 p-10 text-center space-y-3">
                  <FolderKanban className="w-7 h-7 text-indigo-400 mx-auto" />
                  <h3 className="text-sm font-semibold text-zinc-100">
                    No projects created in this workspace
                  </h3>
                  <p className="text-xs text-zinc-400 max-w-md mx-auto">
                    Provision an application project to configure inbound webhook sources, outbound destinations, and scoped API keys.
                  </p>
                  <button
                    type="button"
                    disabled={live && !canCreateLive}
                  onClick={() => setShowCreateProjectModal(true)}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Create Your First Project
                  </button>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {projectInventory.map((proj) => (
                    <div
                      key={proj.id}
                      className={`p-4 rounded-xl bg-[#111113] border space-y-3 ${
                        proj.id === activeProjectId ? 'border-indigo-500/40' : 'border-zinc-800/90'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-2">
                            <h3 className="text-sm font-semibold text-zinc-100">{proj.name}</h3>
                            <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-zinc-400">
                              {proj.environment}
                            </span>
                          </div>
                          <p className="font-mono text-[11px] text-zinc-500 mt-0.5">{proj.id}</p>
                          {live && <p className="text-xs text-zinc-400 mt-1">{proj.accountName} · {proj.role}</p>}
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          {proj.id !== activeProjectId ? (
                            <button
                              onClick={() => setActiveProjectId(proj.id)}
                              className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
                            >
                              Switch →
                            </button>
                          ) : (
                            <span className="text-[11px] font-mono text-emerald-400">Active</span>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              setProjectToDelete(proj);
                              setDeleteConfirmSlug('');
                            }}
                            className="p-1.5 rounded-lg bg-zinc-900 hover:bg-rose-500/15 border border-zinc-800 hover:border-rose-500/30 text-zinc-400 hover:text-rose-300 transition-colors cursor-pointer"
                            disabled={live && (proj.role !== 'owner' || liveInventory.capabilities?.deletion !== true)}
                            title={`Delete ${proj.name}`}
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Data Plane Provisioning
                          </span>
                          <span className="font-mono text-emerald-400 mt-0.5 block">
                            {live ? 'Not reported' : proj.engineProvisioned ? `Synced (${proj.syncedAt})` : 'Pending'}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Period Usage & Resources
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {live ? 'Open project to view live usage' : <>{(proj.eventsThisPeriod || 0).toLocaleString()} ev • {proj.destinationsCount} dest • {proj.sourcesCount} sources • {proj.activeKeysCount} keys</>}
                          </span>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 12. WORKSPACE & TEAM MANAGEMENT VIEW */}
          {activeNav === 'workspace' && (
            <div className="space-y-6">
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                  <h2 className="text-sm font-semibold text-zinc-100">Organization Profile</h2>
                  <div className="space-y-3 text-xs">
                    <div>
                      <label className="text-zinc-400 block mb-1">Workspace Name</label>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          aria-label="Workspace Name"
                          value={workspaceNameInput}
                          onChange={(e) => setWorkspaceNameInput(e.target.value)}
                          className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                        />
                        <button
                          onClick={() => {
                            if (!workspaceNameInput.trim()) { triggerToast('Name required', 'Enter a workspace name.'); return; }
                            setWorkspace((w) => ({ ...w, name: workspaceNameInput.trim() }));
                            triggerToast('Workspace Updated', 'Organization display name saved.');
                          }}
                          className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                        >
                          Save
                        </button>
                      </div>
                    </div>

                    <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Delivery Data Plane</span>
                        <span className="font-mono text-emerald-400">
                          {live?'—':workspace.dataPlaneStatus}
                        </span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Tenant Isolation</span>
                        <span className="font-mono text-zinc-200">{live?'—':workspace.tenantIsolation}</span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Default Protection</span>
                        <span className="font-mono text-indigo-300">{live?'—':'Durable Outbox + Optional Auto-Replay'}</span>
                      </div>
                    </div>
                  </div>
                </div>

                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                  <h2 className="text-sm font-semibold text-zinc-100">Invite Team Collaborator</h2>
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (!inviteEmail.trim()) return;
                      if (userAccount.email.toLowerCase() === inviteEmail.trim().toLowerCase() || teamMembers.some(m => m.email.toLowerCase() === inviteEmail.trim().toLowerCase())) { triggerToast('Already invited', 'This email already belongs to the workspace.'); return; }
                      setTeamMembers((prev) => [
                        ...prev,
                        {
                          id: `mem_${crypto.randomUUID()}`,
                          name: inviteEmail.trim().split('@')[0],
                          email: inviteEmail.trim().toLowerCase(),
                          role: inviteRole,
                          mfaEnabled: false,
                          projectAccess: 'All Projects',
                          status: 'Pending Invite',
                        },
                      ]);
                      setInviteEmail('');
                      triggerToast('Invitation created', `Saved a local invitation for ${inviteEmail}; no email was sent.`);
                    }}
                    className="space-y-3 text-xs"
                  >
                    <input
                      type="email"
                      value={inviteEmail}
                      onChange={(e) => setInviteEmail(e.target.value)}
                      placeholder="colleague@company.com"
                      className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                    />
                    <div className="flex gap-2">
                      <select
                        value={inviteRole}
                        onChange={(e) => setInviteRole(e.target.value)}
                        className="bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-200"
                      >
                        <option value="Admin">Role: Admin</option>
                        <option value="Developer">Role: Developer</option>
                        <option value="Viewer">Role: Viewer</option>
                      </select>
                      <button
                        type="submit"
                        className="flex-1 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                      >
                        Send Workspace Invite
                      </button>
                    </div>
                  </form>
                </div>
              </div>

              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">Member</th>
                      <th className="py-2.5 px-4">Role</th>
                      <th className="py-2.5 px-4">Project Access</th>
                      <th className="py-2.5 px-4">MFA</th>
                      <th className="py-2.5 px-4 text-right">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {teamMembers.length===0 && <tr><td colSpan={5} className="py-10 text-center text-zinc-500">No team members or invitations yet.</td></tr>}
                    {teamMembers.map((m) => (
                      <tr key={m.id}>
                        <td className="py-3 px-4">
                          <div className="font-medium text-zinc-100">{m.name}</div>
                          <div className="text-zinc-500 font-mono text-[11px]">{m.email}</div>
                        </td>
                        <td className="py-3 px-4 font-mono text-indigo-300">{m.role === 'Owner' ? m.role : <select aria-label={'Role for '+m.email} value={m.role} className="rounded-lg border border-zinc-800 bg-[#09090b] p-1.5 text-xs" onChange={e=>{const role=e.target.value;setTeamMembers(prev=>prev.map(member=>member.id===m.id&&member.role!=='Owner'?{...member,role}:member));}}><option>Admin</option><option>Developer</option><option>Viewer</option></select>}</td>
                        <td className="py-3 px-4 text-zinc-400">{m.projectAccess}</td>
                        <td className="py-3 px-4 font-mono">
                          {m.mfaEnabled ? (
                            <span className="text-emerald-400">TOTP Enabled</span>
                          ) : (
                            <span className="text-zinc-500">Not Enrolled</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <div className="flex flex-wrap justify-end items-center gap-2"><StatusPill status={m.status} />{m.role !== 'Owner' && <button type="button" aria-label={'Remove member '+m.email} className="px-2 py-1 rounded-lg border border-zinc-800 text-rose-300" onClick={()=>setMemberToRemove(m)}>{m.status==='Pending Invite'?'Cancel invite':'Remove'}</button>}</div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* 13. API KEYS & SECURITY VIEW */}
          {!showNoProjectEmptyState && activeNav === 'security' && (
            <div className="space-y-6">
              {live ? <LiveKeys key={scope} projectId={activeProjectId}/> : <ApiKeysSection key={scope} environment={activeEnvironment} projectId={activeProjectId} apiKeys={apiKeys} setApiKeys={setApiKeys} />}

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs">
                  <h3 className="text-sm font-semibold text-zinc-100">Authentication & MFA</h3>
                  <div className="flex items-center justify-between py-2 border-b border-zinc-800/70">
                    <span className="text-zinc-300">TOTP Authenticator App</span>
                    <button
                      disabled={live}
                      onClick={() => setMfaEnabled((v) => !v)}
                      className={`px-2.5 py-1 rounded font-mono cursor-pointer ${
                        !live && mfaEnabled
                          ? 'bg-emerald-500/15 text-emerald-300'
                          : 'bg-zinc-800 text-zinc-400'
                      }`}
                    >
                      {live ? '—' : mfaEnabled ? 'Enabled' : 'Disabled'}
                    </button>
                  </div>
                  <div className="flex items-center justify-between py-2">
                    <span className="text-zinc-300">Passwordless Email & Google OAuth</span>
                    <span className="font-mono text-emerald-400">{live ? '—' : 'Active'}</span>
                  </div>
                </div>

                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs">
                  <h3 className="text-sm font-semibold text-zinc-100">
                    Delivery Network Hardening
                  </h3>
                  <div className="flex items-center justify-between py-2 border-b border-zinc-800/70">
                    <span className="text-zinc-300">SSRF & Private-Network Blocklist</span>
                    <button
                      disabled={live}
                      onClick={() => setSsrfProtection((v) => !v)}
                      className={`px-2.5 py-1 rounded font-mono cursor-pointer ${
                        !live && ssrfProtection
                          ? 'bg-emerald-500/15 text-emerald-300'
                          : 'bg-zinc-800 text-zinc-400'
                      }`}
                    >
                      {live ? '—' : ssrfProtection ? 'Enforced' : 'Off'}
                    </button>
                  </div>
                  <div className="flex items-center justify-between py-2">
                    <span className="text-zinc-300">Sensitive Header & Secret Redaction</span>
                    <button
                      disabled={live}
                      onClick={() => setPayloadRedaction((v) => !v)}
                      className={`px-2.5 py-1 rounded font-mono cursor-pointer ${
                        !live && payloadRedaction
                          ? 'bg-emerald-500/15 text-emerald-300'
                          : 'bg-zinc-800 text-zinc-400'
                      }`}
                    >
                      {live ? '—' : payloadRedaction ? 'Enforced' : 'Off'}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* 14. BILLING, FLEX CREDITS BUILDER & QUOTA VIEW */}
          {activeNav === 'billing' && (
            <div className="space-y-6">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {PLAN_TIERS.map((plan) => {
                  const isCurrent = plan.id === currentPlanId;
                  const isFlex = plan.id === 'flex';
                  return (
                    <div
                      key={plan.id}
                      className={`p-5 rounded-xl bg-[#111113] border flex flex-col justify-between space-y-4 ${
                        isCurrent ? 'border-indigo-500/60' : 'border-zinc-800/90'
                      }`}
                    >
                      <div className="space-y-2">
                        <div className="flex items-center justify-between">
                          <span className="text-sm font-semibold text-zinc-100">{plan.name}</span>
                          {isCurrent && (
                            <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 text-[10px] font-mono">
                              {isFlex
                                ? `Active • ${flexPurchasedBalance.toLocaleString()} cr`
                                : 'Current Plan'}
                            </span>
                          )}
                        </div>
                        <div className="flex items-baseline gap-1">
                          <span className="text-2xl font-bold font-mono text-zinc-100">
                            {isFlex ? `$${flexComputedPrice}` : plan.price}
                          </span>
                          <span className="text-xs text-zinc-500">
                            {isFlex
                              ? `for ${(validFlexAmount ? flexCreditAmount.toLocaleString() : '—')} credits`
                              : plan.period}
                          </span>
                        </div>
                        <p className="text-xs font-mono text-emerald-400">
                          {isFlex
                            ? `${(validFlexAmount ? flexCreditAmount.toLocaleString() : '—')} non-expiring credits`
                            : plan.allowanceLabel}
                        </p>
                        <ul className="space-y-1.5 pt-2 text-xs text-zinc-400">
                          {plan.features.map((f) => (
                            <li key={f} className="flex items-start gap-2">
                              <Check className="w-3.5 h-3.5 text-indigo-400 shrink-0 mt-0.5" />
                              <span>{f}</span>
                            </li>
                          ))}
                        </ul>
                      </div>

                      {isFlex ? (
                        <button
                          type="button"
                          onClick={handlePurchaseFlexCredits}
                          disabled={!validFlexAmount}
                          className="w-full py-2 rounded-lg text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white cursor-pointer"
                        >
                          {isCurrent
                            ? `Top Up +${(validFlexAmount ? flexCreditAmount.toLocaleString() : '—')} Credits ($${flexComputedPrice})`
                            : `Buy ${(validFlexAmount ? flexCreditAmount.toLocaleString() : '—')} Flex Credits ($${flexComputedPrice})`}
                        </button>
                      ) : (
                        <button
                          onClick={() => {
                            setCurrentPlanId(plan.id);
                            triggerToast(
                              'Plan Updated',
                              `Switched workspace subscription to ${plan.name} (${plan.allowanceLabel}).`
                            );
                          }}
                          disabled={isCurrent}
                          className={`w-full py-2 rounded-lg text-xs font-medium cursor-pointer ${
                            isCurrent
                              ? 'bg-zinc-900 text-zinc-500 border border-zinc-800 cursor-default'
                              : 'bg-indigo-600 hover:bg-indigo-500 text-white'
                          }`}
                        >
                          {isCurrent ? 'Active Subscription' : `Switch to ${plan.name}`}
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>

              {/* Flex Prepaid Credits of Choice Configurator */}
              <form
                onSubmit={handlePurchaseFlexCredits}
                className="p-5 rounded-xl bg-[#111113] border border-indigo-500/30 space-y-4 text-xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-mono text-[10px] uppercase">
                        Flex Credit Builder
                      </span>
                      <h3 className="text-sm font-semibold text-zinc-100">
                        Purchase Prepaid Credits of Choice
                      </h3>
                    </div>
                    <p className="text-zinc-400 mt-1">{live?'': 'Local billing preview — no payment is collected.'}</p>
                    <p className="text-zinc-400 mt-1">
                      Select a preset pack or enter any custom credit volume ($2.99 per 25,000 non-expiring credits). Auto-replays on failed deliveries never deduct extra credits.
                    </p>
                  </div>

                  {currentPlanId === 'flex' && (
                    <div className="px-3 py-2 rounded-lg bg-[#09090b] border border-zinc-800 text-right">
                      <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                        Current Flex Balance
                      </span>
                      <span className="font-mono text-sm font-semibold text-emerald-400">
                        {flexPurchasedBalance.toLocaleString()} credits
                      </span>
                    </div>
                  )}
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-end">
                  <div className="space-y-1.5">
                    <span className="text-zinc-400 block">Quick Credit Packs</span>
                    <div className="grid grid-cols-4 gap-1.5">
                      {FLEX_PRESET_AMOUNTS.map((amt) => {
                        const activePreset = Number(flexCreditsChoice) === amt;
                        return (
                          <button
                            key={amt}
                            type="button"
                            onClick={() => setFlexCreditsChoice(amt)}
                            className={`py-2 px-2 rounded-lg font-mono text-[11px] border cursor-pointer transition-colors ${
                              activePreset
                                ? 'bg-indigo-600/20 text-indigo-200 border-indigo-500/50'
                                : 'bg-[#09090b] text-zinc-400 border-zinc-800 hover:text-zinc-200'
                            }`}
                          >
                            {amt >= 1000 ? `${amt / 1000}k` : amt}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label className="text-zinc-400 block">
                      Custom Credit Amount (min 5,000)
                    </label>
                    <input
                      type="number"
                      aria-label="Custom Credit Amount"
                      min={5000}
                      max={1000000000}
                      step={5000}
                      required
                      value={flexCreditsChoice}
                      onChange={(e) => setFlexCreditsChoice(e.target.value)}
                      className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                    />
                  </div>

                  <button
                    type="submit"
                    disabled={!validFlexAmount}
                    className="w-full py-2.5 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
                  >
                    <CreditCard className="w-3.5 h-3.5" />
                    <span>
                      Purchase {(validFlexAmount ? flexCreditAmount.toLocaleString() : '—')} Credits • $
                      {flexComputedPrice}
                    </span>
                  </button>
                </div>
              </form>

              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                  <div>
                    <h3 className="text-sm font-semibold text-zinc-100">
                      Prepaid & Subscription Payment History
                    </h3>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Prepaid and fixed-period billing with zero postpaid overage fees
                    </p>
                  </div>
                </div>
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">Date</th>
                      <th className="py-2.5 px-4">Description</th>
                      <th className="py-2.5 px-4">Reference</th>
                      <th className="py-2.5 px-4">Amount</th>
                      <th className="py-2.5 px-4 text-right">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {billingRecords.length === 0 && <tr><td colSpan={5} className="py-10 text-center text-zinc-500">No payment history yet.</td></tr>}
                    {billingRecords.map((rec) => (
                      <tr key={rec.id}>
                        <td className="py-3 px-4 font-mono text-zinc-400">{rec.date}</td>
                        <td className="py-3 px-4 text-zinc-200">{rec.description}</td>
                        <td className="py-3 px-4 font-mono text-[11px] text-zinc-500">
                          {rec.reference}
                        </td>
                        <td className="py-3 px-4 font-mono text-zinc-100">{rec.amount}</td>
                        <td className="py-3 px-4 text-right">
                          <StatusPill status={rec.status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* 15. ACCOUNT MANAGEMENT VIEW (PROFILE, CHANGE EMAIL, SESSIONS & DELETE ACCOUNT) */}
          {activeNav === 'account' && (
            <div className="space-y-6">
              {/* Top Row: Personal Identity & Change Email */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                {/* Personal Profile Card */}
                <form
                  onSubmit={handleSaveProfileName}
                  className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <div>
                      <h2 className="text-sm font-semibold text-zinc-100">Personal Profile</h2>
                      <p className="text-zinc-400 mt-0.5">
                        Manage your personal identity and sign-in credentials
                      </p>
                    </div>
                    <StatusPill status={authenticated ? "Account" : "Preview"} />
                  </div>

                  <div>
                    <label className="text-zinc-400 block mb-1">Full Name</label>
                    <div className="flex gap-2">
                      <input
                        type="text"
                        required
                        aria-label="Full Name"
                        value={profileNameInput}
                        disabled={authenticated}
                        onChange={(e) => setProfileNameInput(e.target.value)}
                        className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                      />
                      <button
                        type="submit"
                        disabled={authenticated}
                        className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer disabled:opacity-50"
                      >
                        Save
                      </button>
                    </div>
                  </div>

                  <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-zinc-400">Account ID</span>
                      <span className="font-mono text-zinc-200">{userAccount.id}</span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-zinc-400">Authentication Method</span>
                      <span className="font-mono text-indigo-300">{userAccount.authProvider}</span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-zinc-400">Member Since</span>
                      <span className="font-mono text-zinc-300">{userAccount.createdAt}</span>
                    </div>
                  </div>
                </form>

                {/* Change Primary Email Card */}
                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 text-xs">
                  <div className="flex items-center justify-between">
                    <div>
                      <h2 className="text-sm font-semibold text-zinc-100">
                        Primary Email Address
                      </h2>
                      <p className="text-zinc-400 mt-0.5">
                        Used for magic-link authentication, billing receipts, and security alerts
                      </p>
                    </div>
                    <Mail className="w-4 h-4 text-indigo-400 shrink-0" />
                  </div>

                  <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 flex items-center justify-between gap-2">
                    <div>
                      <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                        {authenticated ? 'Account email' : 'Preview email'}
                      </span>
                      <span className="font-mono text-zinc-100 mt-0.5 block">
                        {userAccount.email}
                      </span>
                    </div>
                    <StatusPill status={authenticated ? "Account" : "Preview"} />
                  </div>

                  {authenticated && <p className="text-xs text-zinc-400">Email changes require your authenticated account service.</p>}
                  {authenticated || !previewEmailChallenge || !userAccount.pendingEmail ? (
                    <form onSubmit={handleRequestEmailChange} className="space-y-2.5">
                      <label className="text-zinc-400 block">New Email Address</label>
                      <div className="flex gap-2">
                        <input
                          type="email"
                          required
                          value={newEmailInput}
                          disabled={authenticated}
                          onChange={(e) => setNewEmailInput(e.target.value)}
                          placeholder="new-address@yourdomain.com"
                          className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                        />
                        <button
                          type="submit"
                          disabled={authenticated}
                          className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium shrink-0 cursor-pointer disabled:opacity-50"
                        >
                          Send Verification
                        </button>
                      </div>
                    </form>
                  ) : (
                    <form
                      onSubmit={handleVerifyNewEmail}
                      className="p-3.5 rounded-lg bg-amber-500/8 border border-amber-500/30 space-y-3"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-amber-200 font-medium">
                          Confirm change to <span className="font-mono">{userAccount.pendingEmail}</span>
                        </span>
                        <button
                          type="button"
                          onClick={() => { setUserAccount(prev => ({...prev,pendingEmail:''})); setPreviewEmailChallenge(null); setEmailVerifyCode(''); }}
                          className="text-[11px] font-mono text-zinc-400 hover:text-zinc-200 cursor-pointer"
                        >
                          Cancel
                        </button>
                      </div>
                      <div className="flex gap-2">
                        <input aria-label="Verification code"
                          type="text"
                          required
                          maxLength={6}
                          inputMode="numeric"
                          autoComplete="one-time-code"
                          value={emailVerifyCode}
                          onChange={(e) => setEmailVerifyCode(e.target.value)}
                          placeholder="6-digit verification code"
                          className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                        />
                        <button
                          type="submit"
                          className="px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-medium shrink-0 cursor-pointer"
                        >
                          Verify & Switch
                        </button>
                      </div>
                      {previewEmailChallenge && <p className="text-xs text-zinc-400">Local preview code: <code data-testid="preview-email-code" className="font-mono text-zinc-200">{previewEmailChallenge.code}</code> (no email sent)</p>}
                    </form>
                  )}
                </div>
              </div>

              {/* Active Sessions Card */}
              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <ShieldCheck className="w-4 h-4 text-emerald-400" />
                    <div>
                      <h3 className="text-sm font-semibold text-zinc-100">
                        Active Login Sessions ({authenticated?'—':userAccount.activeSessions.length})
                      </h3>
                      <p className="text-xs text-zinc-400 mt-0.5">
                        Devices and CLI sessions currently authenticated with your account
                      </p>
                    </div>
                  </div>
                </div>
                <div className="divide-y divide-zinc-800/70 text-xs">
                  {userAccount.activeSessions.map((sess) => (
                    <div
                      key={sess.id}
                      className="p-4 flex flex-wrap items-center justify-between gap-3"
                    >
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-medium text-zinc-100">{sess.device}</span>
                          {sess.current && <StatusPill status="Active" />}
                        </div>
                        <p className="font-mono text-[11px] text-zinc-500 mt-0.5">
                          IP: {sess.ip} • {sess.lastActive}
                        </p>
                      </div>
                      {!sess.current && (
                        <button
                          type="button"
                          onClick={() => handleRevokeSession(sess.id)}
                          className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-zinc-200 cursor-pointer"
                        >
                          Revoke Session
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              {/* Danger Zone: Delete Account */}
              <div className="p-5 rounded-xl bg-[#111113] border border-rose-500/35 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="space-y-1 text-xs">
                  <div className="flex items-center gap-2 text-rose-400">
                    <ShieldAlert className="w-4 h-4" />
                    <h3 className="text-sm font-semibold text-zinc-100">
                      Danger Zone — Delete Personal Account
                    </h3>
                  </div>
                  <p className="text-zinc-400 leading-relaxed max-w-2xl">
                    Permanently delete your HookStride user account, revoke all active browser and CLI sessions, and remove access to owned workspaces. This action is irreversible.
                  </p>
                </div>
                <button
                  type="button"
                  disabled={authenticated}
                  onClick={() => {
                    setDeleteAccountConfirmText('');
                    setShowDeleteAccountModal(true);
                  }}
                  className="shrink-0 inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-500 text-xs font-medium text-white cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  Delete Account
                </button>
              </div>
            </div>
          )}
          </fieldset>
          </>}
        </main>
      </div>

      {/* MODULAR SLIDE-OVER EVENT INSPECTOR DRAWER */}
      <EventInspectorDrawer
        selectedEvent={selectedEvent}
        copiedId={copiedId}
        onCopy={copyToClipboard}
        onReplay={handleReplayEvent}
        onClose={() => setSelectedEventId(null)}
        live={live}
      />

      {/* ===================================================================== */}
      {/* MODAL: REGISTER INBOUND SOURCE                                        */}
      {/* ===================================================================== */}
      {memberToRemove && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><div role="dialog" aria-modal="true" aria-label="Remove team member" className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><h3 className="text-sm font-semibold text-zinc-100">{memberToRemove.status==='Pending Invite'?'Cancel invitation?':'Remove team member?'}</h3><p className="text-xs text-zinc-400 break-all">{memberToRemove.email} will be removed from this environment's local team.</p><div className="flex justify-end gap-2"><button type="button" className="px-3 py-2 rounded-lg border border-zinc-700 text-xs" onClick={()=>setMemberToRemove(null)}>Cancel</button><button type="button" className="px-3 py-2 rounded-lg bg-rose-600 text-white text-xs" onClick={()=>{setTeamMembers(prev=>prev.filter(m=>m.id!==memberToRemove.id||m.role==='Owner'));setMemberToRemove(null);}}>Confirm Removal</button></div></div></div>}
      {resourceEdit && <ResourceEditDialog key={scope+':'+resourceEdit.item.id} kind={resourceEdit.kind} item={resourceEdit.item} deduplicationReadOnly={live&&resourceEdit.kind==='source'} saving={live&&resourceEdit.kind==='source'&&liveSourceBusy} onCancel={() => setResourceEdit(null)} onSave={values => saveResourceEdit(resourceEdit.kind, resourceEdit.item.id, values)} />}
      {resourceDelete && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><div role="dialog" aria-modal="true" aria-label={'Delete '+resourceDelete.kind} className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><h3 className="text-sm font-semibold text-zinc-100">Delete {resourceDelete.kind}?</h3><p className="text-xs text-zinc-400 break-words">{resourceDelete.item.name} and its connected routes will be removed from this project. Historical event records will remain.</p><div className="flex justify-end gap-2"><button type="button" className="px-3 py-2 rounded-lg border border-zinc-700 text-xs" onClick={() => setResourceDelete(null)}>Cancel</button><button type="button" className="px-3 py-2 rounded-lg bg-rose-600 text-white text-xs" onClick={confirmResourceDeletion}>Confirm Deletion</button></div></div></div>}
      {showAddSourceModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateSource}
            className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-zinc-100">Create Inbound Webhook Source</h3>
              <button
                type="button"
                onClick={() => setShowAddSourceModal(false)}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="text-zinc-400 block mb-1">Provider / Verification Scheme</label>
                <select
                  value={newSourceProvider}
                  onChange={(e) => setNewSourceProvider(e.target.value)}
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                >
                  <option value="Stripe">Stripe (Stripe-Signature HMAC-SHA256)</option>
                  <option value="Paystack">Paystack (x-paystack-signature HMAC-SHA512)</option>
                  <option value="GitHub">GitHub (X-Hub-Signature-256)</option>
                  <option value="Shopify">Shopify (X-Shopify-Hmac-Sha256)</option>
                  <option value="Resend">Resend (svix-signature HMAC-SHA256)</option>
                  <option value="Custom HMAC">Custom HMAC (X-HookStride-Signature)</option>
                </select>
              </div>
              <div>
                <label className="text-zinc-400 block mb-1">Source Display Name</label>
                <input
                  type="text"
                  required
                  value={newSourceName}
                  onChange={(e) => setNewSourceName(e.target.value)}
                  placeholder="e.g. Stripe EU Subscriptions"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowAddSourceModal(false)}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
              >
                Provision Source URL
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: REGISTER DESTINATION (WITH OPTIONAL AUTO-REPLAY CONFIG)        */}
      {/* ===================================================================== */}
      {showAddDestModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateDestination}
            role="dialog" aria-modal="true" aria-label="Register Outbound Destination"
            className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-zinc-100">Register Outbound Destination</h3>
              <button
                type="button"
                onClick={() => setShowAddDestModal(false)}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="text-zinc-400 block mb-1">Destination Name</label>
                <input
                  type="text"
                  required
                  aria-label="Destination Name"
                  value={newDestName}
                  onChange={(e) => setNewDestName(e.target.value)}
                  placeholder="e.g. Analytics Warehouse Hook"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                />
              </div>
              <div>
                <label className="text-zinc-400 block mb-1">HTTPS Receiver URL</label>
                <input
                  type="url"
                  required
                  aria-label="HTTPS Receiver URL"
                  value={newDestUrl}
                  onChange={(e) => setNewDestUrl(e.target.value)}
                  placeholder="https://api.yourdomain.com/webhooks/hookstride"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100"
                />
              </div>

              {/* Optional Auto-Replay Policy Opt-In */}
              <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-2.5">
                <div className="flex items-center justify-between">
                  <div>
                    <span className="font-medium text-zinc-100 block">
                      Automatic Outage Replay (Optional)
                    </span>
                    <span className="text-[11px] text-zinc-500">
                      Drain DLQ automatically when receiver recovers
                    </span>
                  </div>
                  <button
                    type="button"
                    disabled={live||!replayAccess.automatic}
                    onClick={() => setNewDestAutoReplayEnabled((v) => !v)}
                    className={`px-2.5 py-1 rounded font-mono text-[11px] border cursor-pointer ${
                      newDestAutoReplayEnabled
                        ? 'bg-indigo-600/20 text-indigo-200 border-indigo-500/40'
                        : 'bg-zinc-900 text-zinc-400 border-zinc-700'
                    }`}
                  >
                    {!replayAccess.automatic ? 'Flex / Team' : newDestAutoReplayEnabled ? 'Enabled' : 'Off'}
                  </button>
                </div>

                {!live && replayAccess.automatic && newDestAutoReplayEnabled && (
                  <div className="grid grid-cols-2 gap-2 pt-1 font-mono text-[11px]">
                    <select
                      value={newDestAutoReplayMode}
                      onChange={(e) => setNewDestAutoReplayMode(e.target.value)}
                      className="bg-[#111113] border border-zinc-800 rounded px-2 py-1.5 text-zinc-200"
                    >
                      <option value="on-recovery">On Endpoint Recovery</option>
                      <option value="scheduled">Scheduled Sweeps</option>
                    </select>
                    <select
                      value={newDestAutoReplayMaxAttempts}
                      onChange={(e) => setNewDestAutoReplayMaxAttempts(Number(e.target.value))}
                      className="bg-[#111113] border border-zinc-800 rounded px-2 py-1.5 text-zinc-300"
                    >
                      <option value={3}>Max 3 Replays</option>
                      <option value={5}>Max 5 Replays</option>
                      <option value={10}>Max 10 Replays</option>
                    </select>
                  </div>
                )}
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowAddDestModal(false)}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={!canDestination('create')}
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
              >
                Create Destination
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: CREATE PROJECT                                                 */}
      {/* ===================================================================== */}
      {showCreateProjectModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateProject}
            className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-zinc-100">Create Application Project</h3>
              <button
                type="button"
                onClick={() => setShowCreateProjectModal(false)}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="text-zinc-400 block mb-1">Project Display Name</label>
                <input
                  type="text"
                  required
                  value={newProjectName}
                  onChange={(e) => setNewProjectName(e.target.value)}
                  placeholder="e.g. Checkout Core EU"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                />
              </div>
              <div>
                <label className="text-zinc-400 block mb-1">Environment</label>
                <div className="rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100">{activeEnvironment}</div>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowCreateProjectModal(false)}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={projectSaving || (live && !canCreateLive)}
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
              >
                {projectSaving ? 'Provisioning…' : 'Provision Project'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: DELETE PROJECT CONFIRMATION                                    */}
      {/* ===================================================================== */}
      {projectToDelete && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleConfirmDeleteProject}
            className="w-full max-w-md rounded-xl bg-[#111113] border border-rose-500/35 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-rose-400">
                <ShieldAlert className="w-4 h-4" />
                <h3 className="text-sm font-semibold text-zinc-100">Delete Project Permanently</h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  setProjectToDelete(null);
                  setDeleteConfirmSlug('');
                }}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-2.5 text-xs">
              <p className="text-zinc-300 leading-relaxed">
                This will permanently remove <strong className="text-zinc-100">{projectToDelete.name}</strong>,
                deprovision its ingestion URLs, and revoke project-scoped API keys.
              </p>
              <div>
                <label className="text-zinc-400 block mb-1">
                  Type <span className="font-mono text-rose-300">{live ? projectToDelete.name : projectToDelete.slug}</span> to confirm:
                </label>
                <input
                  type="text"
                  required
                  value={deleteConfirmSlug}
                  onChange={(e) => setDeleteConfirmSlug(e.target.value)}
                  placeholder={live ? projectToDelete.name : projectToDelete.slug}
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-rose-500/60"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  setProjectToDelete(null);
                  setDeleteConfirmSlug('');
                }}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={projectSaving || (live ? deleteConfirmSlug !== projectToDelete.name : deleteConfirmSlug.trim() !== projectToDelete.slug)}
                className="px-4 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
              >
                Delete Project
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: DELETE PERSONAL ACCOUNT CONFIRMATION                           */}
      {/* ===================================================================== */}
      {showDeleteAccountModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleConfirmDeleteAccount}
            className="w-full max-w-md rounded-xl bg-[#111113] border border-rose-500/35 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-rose-400">
                <ShieldAlert className="w-4 h-4" />
                <h3 className="text-sm font-semibold text-zinc-100">
                  Delete Account Permanently
                </h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  setShowDeleteAccountModal(false);
                  setDeleteAccountConfirmText('');
                }}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-2.5 text-xs">
              <p className="text-zinc-300 leading-relaxed">
                You are about to permanently delete <strong className="text-zinc-100">{userAccount.fullName}</strong> (
                <span className="font-mono text-zinc-200">{userAccount.email}</span>). All active sessions and personal access tokens will be revoked immediately.
              </p>
              <div>
                <label className="text-zinc-400 block mb-1">
                  Type <span className="font-mono text-rose-300">{userAccount.email}</span> to confirm:
                </label>
                <input
                  type="text"
                  required
                  value={deleteAccountConfirmText}
                  onChange={(e) => setDeleteAccountConfirmText(e.target.value)}
                  placeholder={userAccount.email}
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-rose-500/60"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  setShowDeleteAccountModal(false);
                  setDeleteAccountConfirmText('');
                }}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={deleteAccountConfirmText.trim() !== userAccount.email}
                className="px-4 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
              >
                Permanently Delete Account
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}