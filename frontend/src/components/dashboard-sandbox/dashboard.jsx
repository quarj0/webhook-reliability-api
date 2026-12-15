"use client";

import { useState, useEffect, useMemo } from "react";
import { Activity, Webhook, GitBranch, AlertTriangle, Key, Search, CheckCircle2, Send, X, Layers, CreditCard, Building2, FolderKanban, Bell, LifeBuoy, Radio, Terminal, Menu } from "lucide-react";
import { INITIAL_WORKSPACE, INITIAL_PROJECTS, INITIAL_ENDPOINTS, INITIAL_SOURCES, INITIAL_CONNECTIONS, INITIAL_ISSUES, INITIAL_EVENTS, TRAFFIC_WINDOWS, PLAN_TIERS, INITIAL_TEAM, INITIAL_API_KEYS, INITIAL_BILLING_RECORDS } from "./fixtures";
import { DashboardSidebar } from "./sidebar";
import { DeliveryOverviewSection } from "./overview";
import { SearchableLogsSection } from "./logs";
import { EventInspectorDrawer } from "./inspector";


import { SandboxDlq } from "./view-dlq";
import { SandboxTestStudio } from "./view-test-studio";
import { SandboxSources } from "./view-sources";
import { SandboxDestinations } from "./view-destinations";
import { SandboxRouting } from "./view-routing";
import { SandboxPortal } from "./view-portal";
import { SandboxAlerts } from "./view-alerts";
import { SandboxSupport } from "./view-support";
import { SandboxProjects } from "./view-projects";
import { SandboxWorkspace } from "./view-workspace";
import { SandboxSecurity } from "./view-security";
import { SandboxBilling } from "./view-billing";
import { SandboxShowAddSourceModal } from "./view-add-source-modal";
import { SandboxShowAddDestModal } from "./view-add-dest-modal";
import { SandboxShowCreateProjectModal } from "./view-create-project-modal";

export default function DashboardSandbox() {
  // Sandbox state stays in memory and never operates on an account.
  const [activeNav, setActiveNav] = useState('overview');
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [probingRoute, setProbingRoute] = useState(false);

  const isSandboxEnv = true;

  // Workspace & Project State
  const [workspace, setWorkspace] = useState(INITIAL_WORKSPACE);
  const [workspaceNameInput, setWorkspaceNameInput] = useState(INITIAL_WORKSPACE.name);
  const [projects, setProjects] = useState(INITIAL_PROJECTS);
  const [activeProjectId, setActiveProjectId] = useState(INITIAL_PROJECTS[0].id);
  const [showCreateProjectModal, setShowCreateProjectModal] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [newProjectEnv, setNewProjectEnv] = useState('Production');

  // Core Webhook Entities
  const [sources, setSources] = useState(INITIAL_SOURCES);
  const [endpoints, setEndpoints] = useState(INITIAL_ENDPOINTS);
  const [connections] = useState(INITIAL_CONNECTIONS);
  const [issues, setIssues] = useState(INITIAL_ISSUES);
  const [events, setEvents] = useState(INITIAL_EVENTS);
  const [selectedEventId, setSelectedEventId] = useState(null);

  // Inbound Sources High-Scale Filtering, View Mode & Pagination (100+ sources support)
  const [sourceQuery, setSourceQuery] = useState('');
  const [sourceProviderFilter, setSourceProviderFilter] = useState('All');
  const [sourceStatusFilter, setSourceStatusFilter] = useState('All');
  const [sourceSortBy, setSourceSortBy] = useState('volume');
  const [sourceViewMode, setSourceViewMode] = useState('table');
  const [sourcePage, setSourcePage] = useState(1);
  const [showAddSourceModal, setShowAddSourceModal] = useState(false);
  const [newSourceName, setNewSourceName] = useState('');
  const [newSourceProvider, setNewSourceProvider] = useState('Stripe');
  const SOURCES_PER_PAGE = 12;

  // Searchable Logs State
  const [logQuery, setLogQuery] = useState('');
  const [logSearchScope, setLogSearchScope] = useState('all');
  const [logStatusFilter, setLogStatusFilter] = useState('All');
  const [logHttpClassFilter, setLogHttpClassFilter] = useState('All');
  const [logSourceFilter, setLogSourceFilter] = useState('All');
  const [logDestinationFilter, setLogDestinationFilter] = useState('All');

  // Overview Telemetry Window & Stream
  const [timeWindow, setTimeWindow] = useState('24h');
  const [liveStreamActive, setLiveStreamActive] = useState(true);

  // Interactive Test Webhook Studio State
  const [testDestId, setTestDestId] = useState(INITIAL_ENDPOINTS[0].id);
  const [testSource, setTestSource] = useState('Stripe');
  const [testEventType, setTestEventType] = useState('payment_intent.succeeded');
  const [testSimulateStatus, setTestSimulateStatus] = useState('200');
  const [testPayloadJson, setTestPayloadJson] = useState(
    JSON.stringify(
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
  const [transformInputJson, setTransformInputJson] = useState(
    JSON.stringify(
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
  const [transformEnvelopeMode, setTransformEnvelopeMode] = useState('envelope');
  const [transformTopicRename, setTransformTopicRename] = useState('billing.invoice.settled');

  // Interactive Customer Portal Simulator State
  const [portalSubscribedEvents, setPortalSubscribedEvents] = useState({
    'payment.completed': true,
    'payment.failed': true,
    'refund.processed': true,
    'order.created': false,
    'subscription.cancelled': false,
  });
  const [portalMerchantUrl, setPortalMerchantUrl] = useState('https://merchant-app.example.com/webhooks');

  // Destination Creation & Secret Reveal
  const [revealedSecrets, setRevealedSecrets] = useState({});
  const [copiedId, setCopiedId] = useState(null);
  const [showAddDestModal, setShowAddDestModal] = useState(false);
  const [newDestName, setNewDestName] = useState('');
  const [newDestUrl, setNewDestUrl] = useState('');

  // Team, Security, Billing & Support State
  const [teamMembers, setTeamMembers] = useState(INITIAL_TEAM);
  const [inviteEmail, setInviteEmail] = useState('');
  const [inviteRole, setInviteRole] = useState('Developer');
  const [apiKeys, setApiKeys] = useState(INITIAL_API_KEYS);
  const [newKeyName, setNewKeyName] = useState('');
  const [mfaEnabled, setMfaEnabled] = useState(true);
  const [ssrfProtection, setSsrfProtection] = useState(true);
  const [payloadRedaction, setPayloadRedaction] = useState(true);
  const [currentPlanId, setCurrentPlanId] = useState('team');
  const [billingRecords] = useState(INITIAL_BILLING_RECORDS);
  const [supportPrompt, setSupportPrompt] = useState('');
  const [supportReply, setSupportReply] = useState(
    'Ask any question about delivery retries, HMAC verification, billing allowances, or paste an Event ID for troubleshooting.'
  );

  // Toast Feedback Banner
  const [toast, setToast] = useState(null);

  const activeProject = useMemo(
    () => projects.find((p) => p.id === activeProjectId) || projects[0],
    [projects, activeProjectId]
  );

  const currentPlan = useMemo(
    () => PLAN_TIERS.find((p) => p.id === currentPlanId) || PLAN_TIERS[2],
    [currentPlanId]
  );

  const selectedEvent = useMemo(
    () => events.find((e) => e.id === selectedEventId) || null,
    [events, selectedEventId]
  );

  const triggerToast = (title, message) => {
    setToast({ title, message });
    setTimeout(() => {
      setToast((prev) => (prev?.title === title ? null : prev));
    }, 4000);
  };

  const copyToClipboard = (text, id) => {
    navigator.clipboard?.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1800);
  };

  // Simulated Live Event Stream when active
  useEffect(() => {
    if (!liveStreamActive) return;
    const interval = setInterval(() => {
      const sampleTypes = [
        { source: 'Stripe', type: 'charge.succeeded', ep: endpoints[0], code: 200, status: 'Delivered' },
        { source: 'Paystack', type: 'transfer.success', ep: endpoints[0], code: 200, status: 'Delivered' },
        { source: 'GitHub', type: 'push', ep: endpoints[1], code: 202, status: 'Delivered' },
        { source: 'Resend', type: 'email.delivered', ep: endpoints[2], code: 200, status: 'Delivered' },
      ];
      const pick = sampleTypes[Math.floor(Math.random() * sampleTypes.length)];
      if (!pick.ep) return;
      const randId = `evt_01J9X${Math.random().toString(36).substring(2, 12).toUpperCase()}`;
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
        idempotencyKey: `idem_${Math.random().toString(36).substring(2, 10)}`,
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
          project: activeProject.slug,
          processed_at: new Date().toISOString(),
        },
      };
      setEvents((prev) => [newEvt, ...prev.slice(0, 39)]);
    }, 6500);
    return () => clearInterval(interval);
  }, [liveStreamActive, endpoints, activeProject.slug]);

  // Environment-aware event stream (Testing isolates mock data)
  const envScopedEvents = useMemo(() => {
    if (!isSandboxEnv) return events;
    return events.map((ev) => ({
      ...ev,
      id: ev.id.replace('evt_01', 'evt_test_'),
    }));
  }, [events, isSandboxEnv]);

  // Searchable Logs Filtering Engine
  const filteredEvents = useMemo(() => {
    return envScopedEvents.filter((ev) => {
      if (logStatusFilter !== 'All' && ev.status !== logStatusFilter) return false;
      if (logSourceFilter !== 'All' && ev.source !== logSourceFilter) return false;
      if (logDestinationFilter !== 'All' && ev.destinationId !== logDestinationFilter) return false;
      if (logHttpClassFilter === '2xx' && (ev.httpCode < 200 || ev.httpCode >= 300)) return false;
      if (logHttpClassFilter === '429' && ev.httpCode !== 429) return false;
      if (logHttpClassFilter === '5xx' && ev.httpCode < 500) return false;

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

  // Filtered, Sorted & Paginated Inbound Sources (handles 100+ sources cleanly)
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
  // ACTION HANDLERS
  // ============================================================================
  const handleDispatchTestWebhook = (e) => {
    e?.preventDefault();
    let parsedPayload = {};
    try {
      parsedPayload = JSON.parse(testPayloadJson);
    } catch {
      triggerToast('Invalid JSON Payload', 'Please fix the JSON syntax before dispatching.');
      return;
    }

    const dest = endpoints.find((ep) => ep.id === testDestId) || endpoints[0];
    const httpCode = Number(testSimulateStatus);
    const status = httpCode >= 200 && httpCode < 300 ? 'Delivered' : httpCode === 429 ? 'Retrying' : 'Failed / DLQ';
    const newId = `evt_01J9X${Math.random().toString(36).substring(2, 12).toUpperCase()}`;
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
      idempotencyKey: `idem_test_${Math.random().toString(36).substring(2, 9)}`,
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
              : `Test Studio — Simulated HTTP ${httpCode} failure; queued for retry`,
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

    setEvents((prev) => [dispatched, ...prev]);
    setSelectedEventId(newId);
    triggerToast(
      `Test Event Dispatched (${httpCode})`,
      `Simulated ${testEventType} for ${dest.name}. No request was sent.`
    );
  };

  const handleReplayEvent = async (eventId) => {
    setEvents((prev) =>
      prev.map((ev) => {
        if (ev.id !== eventId && ev.id.replace('evt_01', 'evt_test_') !== eventId) {
          return ev;
        }
        const nextAttempt = ev.attempts.length + 1;
        return {
          ...ev,
          status: 'Delivered',
          httpCode: 200,
          latencyMs: 94,
          relativeTime: 'just now',
          attempts: [
            ...ev.attempts,
            {
              attempt: nextAttempt,
              timestamp: new Date().toTimeString().split(' ')[0],
              status: 200,
              durationMs: 94,
              note: 'Manual Replay — 200 OK acknowledged by receiver',
            },
          ],
        };
      })
    );
    triggerToast(
      isSandboxEnv ? 'Testing Sandbox Replay' : 'Event Replayed',
      `Dispatched replay for ${eventId} and recorded 200 OK.`
    );
  };

  const handleBulkReplay = () => {
    const count = dlqEvents.length;
    if (count === 0) return;
    setEvents((prev) =>
      prev.map((ev) =>
        ev.status === 'Failed / DLQ' || ev.status === 'Retrying'
          ? {
              ...ev,
              status: 'Delivered',
              httpCode: 200,
              latencyMs: 105,
              relativeTime: 'just now',
              attempts: [
                ...ev.attempts,
                {
                  attempt: ev.attempts.length + 1,
                  timestamp: new Date().toTimeString().split(' ')[0],
                  status: 200,
                  durationMs: 105,
                  note: 'Bulk Recovery Replay — 200 OK',
                },
              ],
            }
          : ev
      )
    );
    triggerToast('Bulk Replay Dispatched', `Queued ${count} eligible recovery events for immediate delivery.`);
  };

  const handleToggleEndpoint = (epId) => {
    setEndpoints((prev) =>
      prev.map((ep) => {
        if (ep.id !== epId) return ep;
        const nextStatus = ep.status === 'Paused' ? 'Active' : 'Paused';
        triggerToast(
          `Destination ${nextStatus}`,
          `${ep.name} is now ${nextStatus.toLowerCase()} for new deliveries.`
        );
        return {
          ...ep,
          status: nextStatus,
          circuitState: nextStatus === 'Active' ? 'Closed' : 'Open',
        };
      })
    );
  };

  const handleRotateEndpointSecret = (epId) => {
    const freshSecret = `demo_signing_${Math.random().toString(36).substring(2, 18)}${Math.random()
      .toString(36)
      .substring(2, 18)}`;
    setEndpoints((prev) => prev.map((ep) => (ep.id === epId ? { ...ep, secret: freshSecret } : ep)));
    setRevealedSecrets((prev) => ({ ...prev, [epId]: true }));
    triggerToast('Signing Secret Rotated', 'New HMAC-SHA256 signing credential generated and synced.');
  };

  const handleCreateDestination = (e) => {
    e.preventDefault();
    if (!newDestName.trim() || !newDestUrl.trim()) return;
    if (endpoints.length >= currentPlan.destinationLimit) {
      triggerToast(
        'Destination Limit Reached',
        `Your ${currentPlan.name} plan allows up to ${currentPlan.destinationLimit} destinations.`
      );
      return;
    }
    const created = {
      id: `ep_0${endpoints.length + 1}`,
      name: newDestName.trim(),
      url: newDestUrl.trim(),
      status: 'Active',
      successRate: 100.0,
      avgLatency: 88,
      rateLimit: '60 req/s',
      concurrency: '2 / 12 permits',
      circuitState: 'Closed',
      queueDepth: 0,
      oldestPending: '0ms',
      secret: `demo_signing_${Math.random().toString(36).substring(2, 18)}`,
      events24h: 0,
      lastDelivery: 'Never',
      subscribedTypes: ['*'],
    };
    setEndpoints((prev) => [...prev, created]);
    setNewDestName('');
    setNewDestUrl('');
    setShowAddDestModal(false);
    triggerToast('Destination Registered', `"${created.name}" provisioned with encrypted HMAC secret.`);
  };

  const handleCreateProject = (e) => {
    e.preventDefault();
    if (!newProjectName.trim()) return;
    if (projects.length >= currentPlan.projectLimit) {
      triggerToast(
        'Project Limit Reached',
        `Your ${currentPlan.name} plan supports up to ${currentPlan.projectLimit} projects.`
      );
      return;
    }
    const slug = newProjectName
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-');
    const created = {
      id: `proj_${slug}_${Math.floor(100 + Math.random() * 900)}`,
      name: newProjectName.trim(),
      slug,
      environment: newProjectEnv,
      engineProvisioned: true,
      syncedAt: 'just now',
      eventsThisPeriod: 0,
      destinationsCount: 0,
      sourcesCount: 0,
      activeKeysCount: 1,
    };
    setProjects((prev) => [...prev, created]);
    setActiveProjectId(created.id);
    setNewProjectName('');
    setShowCreateProjectModal(false);
    triggerToast(
      'Project Provisioned',
      `"${created.name}" created and automatically synchronized with the delivery data plane.`
    );
  };

  const handleProbeEndpointReadiness = (endpointPath) => {
    setProbingRoute(true);
    triggerToast('Test mode only', endpointPath + ' is a reference route. No API request was sent.');
    setProbingRoute(false);
  };

  const handleExportLogs = () => {
    const blob = new Blob([JSON.stringify(filteredEvents, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `hookstride-logs-${activeProject.slug}.json`;
    link.click();
    URL.revokeObjectURL(url);
    triggerToast('Logs Exported', `Exported ${filteredEvents.length} filtered log records as JSON.`);
  };

  const handleCreateSource = (e) => {
    e.preventDefault();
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
    const id = `src_${slug}_${Math.floor(100 + Math.random() * 900)}`;
    const created = {
      id,
      name: newSourceName.trim(),
      provider: newSourceProvider,
      ingestUrl: `https://in.hookstride.example.test/src/${id}`,
      verification: verifications[newSourceProvider] || 'HMAC-SHA256',
      deduplication: true,
      accepted24h: 0,
      connectedDestinations: 1,
      status: 'Active',
    };
    setSources((prev) => [created, ...prev]);
    setNewSourceName('');
    setShowAddSourceModal(false);
    setSourcePage(1);
    triggerToast('Inbound Source Created', `Dedicated ingestion URL provisioned for "${created.name}".`);
  };

  const handlePopulateScaleSources = () => {
    if (sources.length > 50) {
      setSources(INITIAL_SOURCES);
      setSourcePage(1);
      triggerToast('Reset Sources', 'Restored default 4 project sources.');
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
    const tenants = ['EU Merchant', 'NG Checkout', 'US Enterprise', 'UK Storefront', 'APAC Partner', 'Mobile SDK', 'ERP Sync', 'Partner Portal'];
    const generated = Array.from({ length: 104 }, (_, idx) => {
      const p = providers[idx % providers.length];
      const t = tenants[idx % tenants.length];
      const num = String(idx + 5).padStart(3, '0');
      const id = `src_${p.provider.toLowerCase().replace(/\s+/g, '_')}_${num}`;
      return {
        id,
        name: `${p.provider} — ${t} #${num}`,
        provider: p.provider,
        ingestUrl: `https://in.hookstride.example.test/src/${id}`,
        verification: p.ver,
        deduplication: true,
        accepted24h: Math.floor(400 + Math.random() * 28000),
        connectedDestinations: 1 + (idx % 3),
        status: idx % 19 === 0 ? 'Paused' : 'Active',
      };
    });
    setSources((prev) => [...prev, ...generated]);
    setSourcePage(1);
    triggerToast(
      '108 Sources Loaded',
      'Simulated 100+ multi-provider sources with instant search, provider pills, and pagination.'
    );
  };

  // ============================================================================
  const navSections = [
    {
      label: 'Observability & Delivery',
      items: [
        { id: 'overview', label: 'Overview', icon: Activity },
        { id: 'logs', label: 'Searchable Logs', icon: Search, badge: `${events.length}` },
        { id: 'dlq', label: 'DLQ & Recovery', icon: AlertTriangle, badge: dlqEvents.length > 0 ? `${dlqEvents.length}` : null },
        { id: 'test-studio', label: 'Test Webhook Studio', icon: Terminal },
      ],
    },
    {
      label: 'Routing & Endpoints',
      items: [
        { id: 'sources', label: 'Inbound Sources', icon: Radio, badge: `${sources.length}` },
        { id: 'destinations', label: 'Destinations', icon: Webhook },
        { id: 'routing', label: 'Routing & Transforms', icon: GitBranch },
        { id: 'portal', label: 'Customer Portal', icon: Layers },
      ],
    },
    {
      label: 'Operations & Support',
      items: [
        { id: 'alerts', label: 'Alerts & Issues', icon: Bell, badge: issues.filter((i) => !i.muted).length },
        { id: 'support', label: 'Support & Docs', icon: LifeBuoy },
      ],
    },
    {
      label: 'Administration',
      items: [
        { id: 'projects', label: 'Projects', icon: FolderKanban },
        { id: 'workspace', label: 'Workspace & Team', icon: Building2 },
        { id: 'security', label: 'API Keys & Security', icon: Key },
        { id: 'billing', label: 'Billing & Quota', icon: CreditCard },
      ],
    },
  ];

  const pageTitles = {
    overview: 'Delivery Overview & Telemetry',
    logs: 'Searchable Event Logs & Inspector',
    dlq: 'Dead Letter Queue & Outage Recovery',
    'test-studio': 'Interactive Test Webhook Studio',
    sources: 'Inbound Webhook Sources',
    destinations: 'Outbound Destinations & Health',
    routing: 'Conditional Routing & Payload Transforms',
    portal: 'Customer-Facing Webhook Portal',
    alerts: 'Failure Alerts & Notification Channels',
    support: 'AI Troubleshooting & Support Tickets',
    projects: 'Project Management & Provisioning',
    workspace: 'Workspace Settings & Collaborators',
    security: 'Scoped API Keys, MFA & Platform Security',
    billing: 'Billing, Prepaid Credits & Plan Quota',
  };

  const trafficSeries = TRAFFIC_WINDOWS[timeWindow] || TRAFFIC_WINDOWS['24h'];
  const maxTrafficVal = Math.max(...trafficSeries.map((d) => d.delivered + d.retried + d.failed), 1);

  return (
    <div className="min-h-screen lg:h-screen lg:overflow-hidden bg-[#09090b] text-zinc-100 flex flex-col lg:flex-row font-sans selection:bg-indigo-500/30 selection:text-indigo-200">
      {/* MODULAR LEFT SIDEBAR (Static + Independent Scroll on Desktop, Slide-Over Drawer on Mobile) */}
      <DashboardSidebar
        currentPlan={currentPlan}
        projects={projects}
        activeProjectId={activeProjectId}
        onSelectProject={setActiveProjectId}
        navSections={navSections}
        activeNav={activeNav}
        onSelectNav={setActiveNav}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
      />

      {/* ===================================================================== */}
      {/* MAIN CONTENT SHELL (Independent Scroll Viewport)                      */}
      {/* ===================================================================== */}
      <div className="flex-1 flex flex-col min-w-0 lg:h-screen lg:overflow-y-auto overscroll-contain">
        {/* Top Bar */}
        <header className="h-14 px-3 sm:px-6 border-b border-zinc-800/90 bg-[#09090b]/95 backdrop-blur sticky top-0 z-20 shrink-0 flex items-center justify-between gap-2 sm:gap-4">
          <div className="flex items-center gap-2.5 min-w-0">
            {/* Mobile Hamburger Button */}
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
            <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-zinc-900 border border-zinc-800 text-zinc-400 shrink-0">
              {activeProject.slug}
            </span>
          </div>

          <div className="flex items-center gap-2 sm:gap-2.5 shrink-0">
            {/* Mobile Environment Indicator Pill */}
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              className={`lg:hidden inline-flex items-center gap-1.5 px-2 py-1 rounded-md text-[11px] font-mono border cursor-pointer ${
                !isSandboxEnv
                  ? 'bg-emerald-500/12 text-emerald-300 border-emerald-500/25'
                  : 'bg-amber-500/12 text-amber-300 border-amber-500/25'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  !isSandboxEnv ? 'bg-emerald-400' : 'bg-amber-400'
                }`}
              />
              {!isSandboxEnv ? 'Prod' : 'Test'}
            </button>

            {/* Quick Log Search Trigger */}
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

            {/* Primary CTA: Send Test Event */}
            <button
              onClick={() => setActiveNav('test-studio')}
              className="inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white shadow-sm shadow-indigo-500/20 transition-colors cursor-pointer"
            >
              <Send className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Send Test Event</span>
            </button>

            {/* System Health Status Badge */}
            <div className="hidden xl:flex items-center gap-2 px-3 py-1.5 rounded-lg bg-emerald-500/8 border border-emerald-500/20 text-xs">
              <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
              <span className="text-emerald-300 font-medium">Simulated Delivery Health</span>
              <span className="text-zinc-500">•</span>
              <span className="font-mono text-emerald-400">99.98%</span>
            </div>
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
          {/* 1. OVERVIEW VIEW */}
          {activeNav === 'overview' && (
            <DeliveryOverviewSection
              dlqEvents={dlqEvents}
              timeWindow={timeWindow}
              setTimeWindow={setTimeWindow}
              trafficSeries={trafficSeries}
              maxTrafficVal={maxTrafficVal}
              endpoints={endpoints}
              events={envScopedEvents}
              liveStreamActive={liveStreamActive}
              setLiveStreamActive={setLiveStreamActive}
              copiedId={copiedId}
              onCopySecret={copyToClipboard}
              onToggleEndpoint={handleToggleEndpoint}
              onOpenAddDestModal={() => setShowAddDestModal(true)}
              onSelectEvent={setSelectedEventId}
              onNavigate={setActiveNav}
              isSandboxEnv={isSandboxEnv}
            />
          )}

          {/* 2. SEARCHABLE LOGS VIEW */}
          {activeNav === 'logs' && (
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
              totalEventsCount={envScopedEvents.length}
              historyDays={currentPlan.historyDays}
              onExportLogs={handleExportLogs}
              onSelectEvent={setSelectedEventId}
              onReplayEvent={handleReplayEvent}
            />
          )}

          {/* 3. DEAD LETTER QUEUE & OUTAGE RECOVERY VIEW */}
          {activeNav === 'dlq' && <SandboxDlq
              setSelectedEventId={setSelectedEventId}
              dlqEvents={dlqEvents}
              handleReplayEvent={handleReplayEvent}
              handleBulkReplay={handleBulkReplay}
             />}

          {/* 4. INTERACTIVE TEST WEBHOOK STUDIO VIEW */}
          {activeNav === 'test-studio' && <SandboxTestStudio
              endpoints={endpoints}
              testDestId={testDestId}
              setTestDestId={setTestDestId}
              testSource={testSource}
              setTestSource={setTestSource}
              testEventType={testEventType}
              setTestEventType={setTestEventType}
              testSimulateStatus={testSimulateStatus}
              setTestSimulateStatus={setTestSimulateStatus}
              testPayloadJson={testPayloadJson}
              setTestPayloadJson={setTestPayloadJson}
              handleDispatchTestWebhook={handleDispatchTestWebhook}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 5. INBOUND SOURCES & CONNECTIONS VIEW (100+ SCALE READY)          */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'sources' && <SandboxSources
              sources={sources}
              setSources={setSources}
              connections={connections}
              sourceQuery={sourceQuery}
              setSourceQuery={setSourceQuery}
              sourceProviderFilter={sourceProviderFilter}
              setSourceProviderFilter={setSourceProviderFilter}
              sourceStatusFilter={sourceStatusFilter}
              setSourceStatusFilter={setSourceStatusFilter}
              sourceSortBy={sourceSortBy}
              setSourceSortBy={setSourceSortBy}
              sourceViewMode={sourceViewMode}
              setSourceViewMode={setSourceViewMode}
              sourcePage={sourcePage}
              setSourcePage={setSourcePage}
              setShowAddSourceModal={setShowAddSourceModal}
              SOURCES_PER_PAGE={SOURCES_PER_PAGE}
              copiedId={copiedId}
              copyToClipboard={copyToClipboard}
              filteredSources={filteredSources}
              totalSourcePages={totalSourcePages}
              paginatedSources={paginatedSources}
              sourceProviderCounts={sourceProviderCounts}
              handlePopulateScaleSources={handlePopulateScaleSources}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 6. DESTINATIONS VIEW                                              */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'destinations' && <SandboxDestinations
              endpoints={endpoints}
              revealedSecrets={revealedSecrets}
              setRevealedSecrets={setRevealedSecrets}
              setShowAddDestModal={setShowAddDestModal}
              currentPlan={currentPlan}
              triggerToast={triggerToast}
              handleToggleEndpoint={handleToggleEndpoint}
              handleRotateEndpointSecret={handleRotateEndpointSecret}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 7. ROUTING & INTERACTIVE TRANSFORMATION STUDIO                    */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'routing' && <SandboxRouting
              probingRoute={probingRoute}
              transformInputJson={transformInputJson}
              setTransformInputJson={setTransformInputJson}
              transformEnvelopeMode={transformEnvelopeMode}
              setTransformEnvelopeMode={setTransformEnvelopeMode}
              transformTopicRename={transformTopicRename}
              setTransformTopicRename={setTransformTopicRename}
              transformedOutputPreview={transformedOutputPreview}
              handleProbeEndpointReadiness={handleProbeEndpointReadiness}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 8. INTERACTIVE CUSTOMER-FACING WEBHOOK PORTAL                     */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'portal' && <SandboxPortal
              probingRoute={probingRoute}
              portalSubscribedEvents={portalSubscribedEvents}
              setPortalSubscribedEvents={setPortalSubscribedEvents}
              portalMerchantUrl={portalMerchantUrl}
              setPortalMerchantUrl={setPortalMerchantUrl}
              triggerToast={triggerToast}
              handleProbeEndpointReadiness={handleProbeEndpointReadiness}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 9. ALERTS & NOTIFICATION CHANNELS VIEW                            */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'alerts' && <SandboxAlerts
              issues={issues}
              setIssues={setIssues}
              triggerToast={triggerToast}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 10. SUPPORT & AI ASSISTANT VIEW                                   */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'support' && <SandboxSupport
              supportPrompt={supportPrompt}
              setSupportPrompt={setSupportPrompt}
              supportReply={supportReply}
              setSupportReply={setSupportReply}
              activeProject={activeProject}
              triggerToast={triggerToast}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 11. PROJECTS MANAGEMENT VIEW                                      */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'projects' && <SandboxProjects
              projects={projects}
              activeProjectId={activeProjectId}
              setActiveProjectId={setActiveProjectId}
              setShowCreateProjectModal={setShowCreateProjectModal}
              currentPlan={currentPlan}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 12. WORKSPACE & TEAM MANAGEMENT VIEW                              */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'workspace' && <SandboxWorkspace
              workspace={workspace}
              setWorkspace={setWorkspace}
              workspaceNameInput={workspaceNameInput}
              setWorkspaceNameInput={setWorkspaceNameInput}
              teamMembers={teamMembers}
              setTeamMembers={setTeamMembers}
              inviteEmail={inviteEmail}
              setInviteEmail={setInviteEmail}
              inviteRole={inviteRole}
              setInviteRole={setInviteRole}
              triggerToast={triggerToast}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 13. API KEYS & SECURITY VIEW                                      */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'security' && <SandboxSecurity
              apiKeys={apiKeys}
              setApiKeys={setApiKeys}
              newKeyName={newKeyName}
              setNewKeyName={setNewKeyName}
              mfaEnabled={mfaEnabled}
              setMfaEnabled={setMfaEnabled}
              ssrfProtection={ssrfProtection}
              setSsrfProtection={setSsrfProtection}
              payloadRedaction={payloadRedaction}
              setPayloadRedaction={setPayloadRedaction}
              activeProject={activeProject}
              triggerToast={triggerToast}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 14. BILLING & QUOTA VIEW                                          */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'billing' && <SandboxBilling
              currentPlanId={currentPlanId}
              setCurrentPlanId={setCurrentPlanId}
              billingRecords={billingRecords}
              triggerToast={triggerToast}
             />}
        </main>
      </div>

      {/* MODULAR SLIDE-OVER EVENT INSPECTOR DRAWER */}
      <EventInspectorDrawer
        selectedEvent={selectedEvent}
        copiedId={copiedId}
        onCopy={copyToClipboard}
        onReplay={handleReplayEvent}
        onClose={() => setSelectedEventId(null)}
      />

      {/* ===================================================================== */}
      {/* MODAL: REGISTER INBOUND SOURCE                                        */}
      {/* ===================================================================== */}
      {showAddSourceModal && <SandboxShowAddSourceModal
              setShowAddSourceModal={setShowAddSourceModal}
              newSourceName={newSourceName}
              setNewSourceName={setNewSourceName}
              newSourceProvider={newSourceProvider}
              setNewSourceProvider={setNewSourceProvider}
              handleCreateSource={handleCreateSource}
             />}

      {/* ===================================================================== */}
      {/* MODAL: REGISTER DESTINATION                                           */}
      {/* ===================================================================== */}
      {showAddDestModal && <SandboxShowAddDestModal
              setShowAddDestModal={setShowAddDestModal}
              newDestName={newDestName}
              setNewDestName={setNewDestName}
              newDestUrl={newDestUrl}
              setNewDestUrl={setNewDestUrl}
              handleCreateDestination={handleCreateDestination}
             />}

      {/* ===================================================================== */}
      {/* MODAL: CREATE PROJECT                                                 */}
      {/* ===================================================================== */}
      {showCreateProjectModal && <SandboxShowCreateProjectModal
              setShowCreateProjectModal={setShowCreateProjectModal}
              newProjectName={newProjectName}
              setNewProjectName={setNewProjectName}
              newProjectEnv={newProjectEnv}
              setNewProjectEnv={setNewProjectEnv}
              handleCreateProject={handleCreateProject}
             />}
    </div>
  );
}
