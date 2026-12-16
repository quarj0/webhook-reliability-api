"use client";

import { useState, useEffect, useMemo, useCallback } from "react";
import { Activity, Trash2, Webhook, GitBranch, AlertTriangle, Key, Search, CheckCircle2, Send, X, UserCog, Layers, CreditCard, Building2, FolderKanban, Bell, LifeBuoy, Radio, Terminal, Menu } from "lucide-react";
import { INITIAL_WORKSPACE, INITIAL_PROJECTS, INITIAL_ENDPOINTS, INITIAL_SOURCES, INITIAL_CONNECTIONS, INITIAL_ISSUES, INITIAL_EVENTS, TRAFFIC_WINDOWS, PLAN_TIERS, INITIAL_TEAM, INITIAL_API_KEYS, INITIAL_BILLING_RECORDS } from "./fixtures";
import { CustomerPortalUnavailable, DashboardNoProjects, DashboardUnavailableAccountControls } from "../dashboard-reference-states";
import { DashboardTopbar } from "../dashboard-frame";
import { DashboardSidebar } from "./sidebar";
import { DeliveryOverviewSection } from "./overview";
import { SearchableLogsSection } from "./logs";
import { EventInspectorDrawer } from "./inspector";


import { SandboxDlq } from "./view-dlq";
import { SandboxTestStudio } from "./view-test-studio";
import { SandboxSources } from "./view-sources";
import { SandboxDestinations } from "./view-destinations";
import { SandboxRouting } from "./view-routing";
import { SandboxAlerts } from "./view-alerts";
import { SandboxSupport } from "./view-support";
import { SandboxProjects } from "./view-projects";
import { SandboxWorkspace } from "./view-workspace";
import { SandboxSecurity } from "./view-security";
import { SandboxBilling } from "./view-billing";
import { SandboxShowAddSourceModal } from "./view-add-source-modal";
import { SandboxShowAddDestModal } from "./view-add-dest-modal";
import { SandboxShowCreateProjectModal } from "./view-create-project-modal";

const EMPTY_PROJECT = { sources: [], endpoints: [], connections: [], issues: [], events: [], apiKeys: [] };
const SEED_PROJECTS = {
  [INITIAL_PROJECTS[0].id]: {
    sources: INITIAL_SOURCES, endpoints: INITIAL_ENDPOINTS, connections: INITIAL_CONNECTIONS,
    issues: INITIAL_ISSUES, events: INITIAL_EVENTS, apiKeys: INITIAL_API_KEYS,
  },
};

function useSandboxProjectData(projectId) {
  const [data, setData] = useState(SEED_PROJECTS);
  const updateProject = useCallback((key, updater) => {
    if (!projectId) return;
    setData(prev => {
      const current = prev[projectId] ?? EMPTY_PROJECT;
      return { ...prev, [projectId]: {
        ...current,
        [key]: typeof updater === "function" ? updater(current[key]) : updater,
      } };
    });
  }, [projectId]);
  return [data[projectId] ?? EMPTY_PROJECT, updateProject, setData];
}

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
  const [projectToDelete, setProjectToDelete] = useState(null);
  const [deleteConfirmSlug, setDeleteConfirmSlug] = useState('');
  const [showCreateProjectModal, setShowCreateProjectModal] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [newProjectEnv, setNewProjectEnv] = useState('Production');

  const [projectData, updateProject, setProjectData] = useSandboxProjectData(activeProjectId);
  const { sources, endpoints, connections, issues, events, apiKeys } = projectData;
  const setSources = (value) => updateProject('sources', value);
  const setEndpoints = (value) => updateProject('endpoints', value);
  const setIssues = (value) => updateProject('issues', value);
  const setEvents = useCallback((value) => updateProject('events', value), [updateProject]);
  const setApiKeys = (value) => updateProject('apiKeys', value);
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

  // Delivery Inspector State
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
  const [newKeyName, setNewKeyName] = useState('');
  const [mfaEnabled, setMfaEnabled] = useState(true);
  const [currentPlanId, setCurrentPlanId] = useState('team');
  const [billingRecords, setBillingRecords] = useState(INITIAL_BILLING_RECORDS);
  const [flexCreditsChoice, setFlexCreditsChoice] = useState(50000);
  const [flexPurchasedBalance, setFlexPurchasedBalance] = useState(0);
  const desiredFlexCredits = Math.min(250000, Math.max(5000, Math.round(Number(flexCreditsChoice) || 25000)));
  const flexComputedPrice = (desiredFlexCredits * 2.99 / 25000).toFixed(2);
  const handlePurchaseFlexCredits = (event) => {
    event?.preventDefault();
    setCurrentPlanId('flex');
    setFlexPurchasedBalance(previous => (currentPlanId === 'flex' ? previous : 0) + desiredFlexCredits);
    setBillingRecords(previous => [{
      id: crypto.randomUUID(),
      date: new Date().toISOString().slice(0, 10),
      description: `Simulated Flex credit purchase (+${desiredFlexCredits.toLocaleString()})`,
      reference: 'Test Mode',
      amount: `$${flexComputedPrice}`,
      status: 'Active',
    }, ...previous]);
    triggerToast('Flex purchase simulated', 'No payment was made and no live credits were added.');
  };
  const [supportPrompt, setSupportPrompt] = useState('');
  const [supportReply, setSupportReply] = useState(
    'Ask any question about delivery retries, HMAC verification, billing allowances, or paste an Event ID for troubleshooting.'
  );

  // Toast Feedback Banner
  const [toast, setToast] = useState(null);

  const activeProject = useMemo(
    () => projects.find((p) => p.id === activeProjectId) ?? null,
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
    if (!liveStreamActive || !activeProject || !endpoints.length) return;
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
  }, [liveStreamActive, endpoints, activeProject, setEvents]);

  // Environment-aware event stream (Testing isolates mock data)
  const envScopedEvents = useMemo(() => {
    if (!isSandboxEnv) return events;
    return events.map((ev) => ({
      ...ev,
      id: ev.id.replace('evt_01', 'evt_test_'),
    }));
  }, [events, isSandboxEnv]);

  // Delivery Inspector Filtering Engine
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
    const dest = endpoints.find((ep) => ep.id === testDestId) ?? endpoints[0];
    if (!dest) {
      triggerToast('No test destination', 'Add a destination in Test Mode before dispatching.');
      return;
    }
    let parsedPayload = {};
    try {
      parsedPayload = JSON.parse(testPayloadJson);
    } catch {
      triggerToast('Invalid JSON Payload', 'Please fix the JSON syntax before dispatching.');
      return;
    }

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
    const freshSecret = `demo_signing_${crypto.randomUUID()}`;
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
      secret: `demo_signing_${crypto.randomUUID()}`,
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
      id: `proj_${slug}_${crypto.randomUUID()}`,
      name: newProjectName.trim(),
      slug,
      environment: newProjectEnv,
      engineProvisioned: true,
      syncedAt: 'just now',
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
      `"${created.name}" created and automatically synchronized with the delivery data plane.`
    );
  };

  const handleConfirmDeleteProject = (e) => {
    e.preventDefault();
    if (!projectToDelete || deleteConfirmSlug.trim() !== projectToDelete.slug) return;
    const id = projectToDelete.id;
    const remaining = projects.filter(project => project.id !== id);
    setProjects(remaining);
    setProjectData(prev => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
    if (activeProjectId === id) setActiveProjectId(remaining[0]?.id ?? null);
    setSelectedEventId(null);
    setProjectToDelete(null);
    setDeleteConfirmSlug('');
    if (!remaining.length) setActiveNav('overview');
    triggerToast('Test project deleted', 'Only mock data was removed.');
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
        { id: 'logs', label: 'Delivery Inspector', icon: Search, badge: events.length || null },
        { id: 'dlq', label: 'DLQ & Recovery', icon: AlertTriangle, badge: dlqEvents.length > 0 ? `${dlqEvents.length}` : null },
        { id: 'test-studio', label: 'Test Webhook Studio', icon: Terminal },
      ],
    },
    {
      label: 'Routing & Endpoints',
      items: [
        { id: 'sources', label: 'Inbound Sources', icon: Radio, badge: sources.length || null },
        { id: 'destinations', label: 'Destinations', icon: Webhook },
        { id: 'routing', label: 'Routing & Transforms', icon: GitBranch },
        { id: 'portal', label: 'Customer Portal', icon: Layers, badge: 'Unavailable' },
      ],
    },
    {
      label: 'Operations & Support',
      items: [
        { id: 'alerts', label: 'Alerts & Issues', icon: Bell, badge: issues.filter((i) => !i.muted).length || null },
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
        { id: 'account', label: 'Account Settings', icon: UserCog },
      ],
    },
  ];

  const pageTitles = {
    overview: 'Delivery Overview & Telemetry',
    logs: 'Delivery Inspector',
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
    account: 'Account Settings',
  };

  const sampleSeries = TRAFFIC_WINDOWS[timeWindow] || TRAFFIC_WINDOWS['24h'];
  const trafficSeries = activeProject?.id === INITIAL_PROJECTS[0].id
    ? sampleSeries
    : sampleSeries.map(({ label }) => ({ label, delivered: 0, retried: 0, failed: 0 }));
  const showNoProjectEmptyState = !activeProject && !['projects', 'workspace', 'billing', 'support', 'account'].includes(activeNav);
  const maxTrafficVal = Math.max(...trafficSeries.map((d) => d.delivered + d.retried + d.failed), 1);

  return (
    <div className="hs-sandbox-frame min-h-screen lg:h-screen lg:overflow-hidden bg-[#09090b] text-zinc-100 flex flex-col lg:flex-row font-sans selection:bg-indigo-500/30 selection:text-indigo-200">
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
        <DashboardTopbar
          menu={<button type="button" onClick={() => setMobileNavOpen(true)}
            className="hs-sandbox-menu lg:hidden rounded-lg border border-zinc-800 bg-[#111113] p-2"
            aria-expanded={mobileNavOpen} aria-label="Open navigation menu"><Menu size={16} /></button>}
          heading={<>
            <h1 className="hs-console-heading" title={pageTitles[activeNav]}>{pageTitles[activeNav]}</h1>
            <span className={"hs-console-project-slug" + (activeProject ? "" : " hs-no-project-slug")}>{activeProject?.slug ?? "no-project"}</span>
          </>}
          actions={<>
            <button type="button" className="hs-dashboard-log-search" onClick={() => setActiveNav('logs')}>
              <Search size={14} aria-hidden="true" /><span>Search event logs</span>
            </button>
            <button type="button" className="hs-dashboard-test-action" aria-label="Send test event" onClick={() => setActiveNav('test-studio')}>
              <Send size={14} aria-hidden="true" /><span>Send Test Event</span>
            </button>
            <button type="button" onClick={() => setActiveNav('account')} aria-label="Account Settings"
              className="hidden items-center gap-1.5 rounded-lg border border-zinc-800 bg-[#111113] px-2.5 py-1.5 text-xs text-zinc-300 sm:inline-flex">
              <UserCog size={14} aria-hidden="true" /><span>Demo account</span>
            </button>
          </>}
        />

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
          {showNoProjectEmptyState && <DashboardNoProjects
            onCreate={() => setShowCreateProjectModal(true)}
            onManage={() => setActiveNav('projects')}
          />}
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
              liveStreamActive={liveStreamActive}
              setLiveStreamActive={setLiveStreamActive}
              copiedId={copiedId}
              onCopySecret={copyToClipboard}
              onToggleEndpoint={handleToggleEndpoint}
              onOpenAddDestModal={() => setShowAddDestModal(true)}
              onSelectEvent={setSelectedEventId}
              onNavigate={setActiveNav}
              isSandboxEnv={isSandboxEnv}
              hasSampleTelemetry={activeProject?.id === INITIAL_PROJECTS[0].id}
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
              totalEventsCount={envScopedEvents.length}
              historyDays={currentPlan.historyDays}
              onExportLogs={handleExportLogs}
              onSelectEvent={setSelectedEventId}
              onReplayEvent={handleReplayEvent}
            />
          )}

          {/* 3. DEAD LETTER QUEUE & OUTAGE RECOVERY VIEW */}
          {!showNoProjectEmptyState && activeNav === 'dlq' && <SandboxDlq
              setSelectedEventId={setSelectedEventId}
              dlqEvents={dlqEvents}
              handleReplayEvent={handleReplayEvent}
              handleBulkReplay={handleBulkReplay}
             />}

          {/* 4. INTERACTIVE TEST WEBHOOK STUDIO VIEW */}
          {!showNoProjectEmptyState && activeNav === 'test-studio' && <SandboxTestStudio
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
          {!showNoProjectEmptyState && activeNav === 'sources' && <SandboxSources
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
          {!showNoProjectEmptyState && activeNav === 'destinations' && <SandboxDestinations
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
          {!showNoProjectEmptyState && activeNav === 'routing' && <SandboxRouting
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
          {!showNoProjectEmptyState && activeNav === 'portal' && <CustomerPortalUnavailable />}

          {/* ----------------------------------------------------------------- */}
          {/* 9. ALERTS & NOTIFICATION CHANNELS VIEW                            */}
          {/* ----------------------------------------------------------------- */}
          {!showNoProjectEmptyState && activeNav === 'alerts' && <SandboxAlerts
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
              onDeleteProject={(project) => {
                setDeleteConfirmSlug('');
                setProjectToDelete(project);
              }}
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
          {!showNoProjectEmptyState && activeNav === 'security' && <SandboxSecurity
              apiKeys={apiKeys}
              setApiKeys={setApiKeys}
              newKeyName={newKeyName}
              setNewKeyName={setNewKeyName}
              mfaEnabled={mfaEnabled}
              setMfaEnabled={setMfaEnabled}
              activeProject={activeProject}
              triggerToast={triggerToast}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 14. BILLING & QUOTA VIEW                                          */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'account' && <div className="space-y-4">
            <section className="rounded-xl border border-zinc-800 bg-[#111113] p-5 text-xs">
              <h2 className="text-sm font-semibold">Profile and access</h2>
              <p className="mt-1 text-zinc-400">Demo account · demo@example.test</p>
            </section>
            <DashboardUnavailableAccountControls />
          </div>}

          {activeNav === 'billing' && <SandboxBilling
              currentPlanId={currentPlanId}
              setCurrentPlanId={setCurrentPlanId}
              billingRecords={billingRecords}
              handlePurchaseFlexCredits={handlePurchaseFlexCredits}
              flexCreditsChoice={flexCreditsChoice}
              setFlexCreditsChoice={setFlexCreditsChoice}
              flexComputedPrice={flexComputedPrice}
              flexPurchasedBalance={flexPurchasedBalance}
              triggerToast={triggerToast}
             />}
        </main>
      </div>

      {projectToDelete && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form role="dialog" aria-modal="true" aria-labelledby="hs-delete-test-project"
            onSubmit={handleConfirmDeleteProject}
            className="w-full max-w-md rounded-xl bg-[#111113] border border-rose-500/35 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-rose-400">
                <Trash2 className="w-4 h-4" />
                <h3 id="hs-delete-test-project" className="text-sm font-semibold text-zinc-100">Delete Test Project</h3>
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
                This removes <strong className="text-zinc-100">{projectToDelete.name}</strong> and its mock data from Test Mode only.
              </p>
              <div>
                <label className="text-zinc-400 block mb-1">
                  Type <span className="font-mono text-rose-300">{projectToDelete.slug}</span> to confirm:
                </label>
                <input
                  type="text"
                  required
                  value={deleteConfirmSlug}
                  onChange={(e) => setDeleteConfirmSlug(e.target.value)}
                  aria-label="Project slug"
                  placeholder={projectToDelete.slug}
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
                disabled={deleteConfirmSlug.trim() !== projectToDelete.slug}
                className="px-4 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
              >
                Delete Test Project
              </button>
            </div>
          </form>
        </div>
      )}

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
