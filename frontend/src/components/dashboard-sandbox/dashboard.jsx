"use client";

import { useState, useEffect, useMemo, useCallback, useSyncExternalStore } from "react";
import { Activity, ChartNoAxesColumn, Trash2, Webhook, GitBranch, AlertTriangle, Key, Search, CheckCircle2, Send, X, UserCog, ExternalLink, Layers, CreditCard, Building2, FolderKanban, Bell, LifeBuoy, Radio, Terminal, Menu } from "lucide-react";
import { INITIAL_WORKSPACE, INITIAL_PROJECTS, INITIAL_ENDPOINTS, INITIAL_SOURCES, INITIAL_CONNECTIONS, INITIAL_ISSUES, INITIAL_EVENTS, PLAN_TIERS, INITIAL_TEAM, INITIAL_API_KEYS, INITIAL_BILLING_RECORDS } from "./fixtures";
import { CustomerPortalUnavailable, DashboardNoProjects } from "../dashboard-reference-states";
import { ThemeToggle } from "../theme-toggle";
import { DashboardTopbar } from "../dashboard-frame";
import { simulateSandboxAutoReplay } from "./sandbox-auto-replay";
import { sandboxEventId, sandboxOutcomeSeries, sandboxHeadlineMetrics } from "./sandbox-telemetry";
import { createSandboxStore } from "./sandbox-store";
import { DashboardSidebar } from "./sidebar";
import { DeliveryOverviewSection } from "./overview";
import { SearchableLogsSection } from "./logs";
import { EventInspectorDrawer } from "./inspector";


import { SandboxDlq } from "./view-dlq";
import { SandboxTestStudio } from "./view-test-studio";
import { SandboxSources } from "./view-sources";
import { SandboxDestinations } from "./view-destinations";
import { SandboxConnectionManager } from "./view-connections";
import { SandboxRouting } from "./view-routing";
import { SandboxAnalytics } from "./view-analytics";
import { SandboxAlerts } from "./view-alerts";
import { SandboxSupport } from "./view-support";
import { SandboxProjectSettings } from "./view-project-settings";
import { SandboxProjects } from "./view-projects";
import { SandboxWorkspace } from "./view-workspace";
import { SandboxAccount } from "./view-account";
import { SandboxSecurity } from "./view-security";
import { SandboxBilling } from "./view-billing";
import { SandboxShowAddSourceModal } from "./view-add-source-modal";
import { SandboxShowAddDestModal } from "./view-add-dest-modal";
import { SandboxShowCreateProjectModal } from "./view-create-project-modal";

const defaultReplayPolicy = (enabled = false) => ({ enabled, mode: "on-recovery", maxAttempts: 5, windowHours: 24 });
const getReplayPolicy = (endpoint) => endpoint.autoReplay ?? defaultReplayPolicy(Boolean(endpoint.deliveryPolicy?.autoReplay));

const EMPTY_PROJECT = { sources: [], endpoints: [], connections: [], issues: [], events: [], apiKeys: [] };
const SEED_PROJECTS = {
  [INITIAL_PROJECTS[0].id]: {
    sources: INITIAL_SOURCES, endpoints: INITIAL_ENDPOINTS, connections: INITIAL_CONNECTIONS,
    issues: INITIAL_ISSUES, events: INITIAL_EVENTS, apiKeys: INITIAL_API_KEYS,
  },
};

const INITIAL_SANDBOX_STATE = {
  workspace: INITIAL_WORKSPACE,
  projects: INITIAL_PROJECTS,
  activeProjectId: INITIAL_PROJECTS[0].id,
  projectData: SEED_PROJECTS,
  teamMembers: INITIAL_TEAM,
  mfaEnabled: true,
  currentPlanId: 'team',
  billingRecords: INITIAL_BILLING_RECORDS,
  flexPurchasedBalance: 0,
};

function validSandboxState(value) {
  return value &&
    typeof value.workspace?.name === 'string' &&
    Array.isArray(value.projects) && value.projects.every(project =>
      typeof project?.id === 'string' && typeof project.name === 'string' && typeof project.slug === 'string') &&
    (value.activeProjectId === null || value.projects.some(project => project.id === value.activeProjectId)) &&
    value.projectData && typeof value.projectData === 'object' && !Array.isArray(value.projectData) &&
    Object.values(value.projectData).every(project =>
      project && Object.keys(EMPTY_PROJECT).every(field => Array.isArray(project[field]))) &&
    Array.isArray(value.teamMembers) && Array.isArray(value.billingRecords) &&
    typeof value.mfaEnabled === 'boolean' &&
    PLAN_TIERS.some(plan => plan.id === value.currentPlanId) &&
    Number.isFinite(value.flexPurchasedBalance);
}

export default function DashboardSandbox({ storageScope }) {
  const store = useMemo(
    () => createSandboxStore(storageScope, INITIAL_SANDBOX_STATE, validSandboxState),
    [storageScope]
  );
  const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  if (!snapshot.ready) {
    return <main className="hs-sandbox-frame min-h-screen p-8 text-zinc-100" role="status">Loading Test Mode…</main>;
  }
  return <SandboxDashboardContent store={store} snapshot={snapshot} />;
}

function SandboxDashboardContent({ store, snapshot }) {
  const {
    workspace, projects, activeProjectId, projectData: allProjectData, teamMembers,
    mfaEnabled, currentPlanId, billingRecords, flexPurchasedBalance,
  } = snapshot.state;
  function setSandboxField(field, value) {
    store.update(state => ({
      ...state,
      [field]: typeof value === 'function' ? value(state[field]) : value,
    }));
  }
  const setWorkspace = (value) => setSandboxField('workspace', value);
  const setActiveProjectId = (value) => store.update(state =>
    state.projects.some(project => project.id === value) ? { ...state, activeProjectId: value } : state);
  const setTeamMembers = (value) => setSandboxField('teamMembers', value);
  const setMfaEnabled = (value) => setSandboxField('mfaEnabled', value);
  const setCurrentPlanId = (value) => setSandboxField('currentPlanId', value);

  const [activeNav, setActiveNav] = useState('overview');
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const isSandboxEnv = true;

  // Workspace & Project State
  const [workspaceNameInput, setWorkspaceNameInput] = useState(workspace.name);
  const [projectToDelete, setProjectToDelete] = useState(null);
  const [deleteConfirmSlug, setDeleteConfirmSlug] = useState('');
  const [showCreateProjectModal, setShowCreateProjectModal] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [newProjectEnv, setNewProjectEnv] = useState('Production');

  const projectData = allProjectData[activeProjectId] ?? EMPTY_PROJECT;
  const updateProject = useCallback((key, updater) => {
    if (!activeProjectId) return;
    store.update(state => {
      if (!state.projects.some(project => project.id === activeProjectId)) return state;
      const current = state.projectData[activeProjectId] ?? EMPTY_PROJECT;
      if (typeof key === 'function') {
        const next = key(current);
        return next === current ? state : { ...state, projectData: { ...state.projectData, [activeProjectId]: next } };
      }
      return { ...state, projectData: { ...state.projectData, [activeProjectId]: {
        ...current,
        [key]: typeof updater === 'function' ? updater(current[key]) : updater,
      } } };
    });
  }, [activeProjectId, store]);
  const { sources, endpoints, connections, issues, events, apiKeys } = projectData;
  const setSources = (value) => updateProject('sources', value);
  const setEndpoints = (value) => updateProject('endpoints', value);
  const setIssues = (value) => updateProject('issues', value);
  const setEvents = useCallback((value) => updateProject('events', value), [updateProject]);
  const setApiKeys = (value) => updateProject('apiKeys', value);
  const [selectedEventId, setSelectedEventId] = useState(null);
  const [attemptSelection, setAttemptSelection] = useState(null);
  const openLog = (eventId, attempt) => {
    setSelectedEventId(eventId);
    setAttemptSelection(attempt ? { eventId, attempt } : null);
  };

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
  const [newDestinationAutoReplay, setNewDestinationAutoReplay] = useState(() => defaultReplayPolicy(true));
  const canAutoReplay = ["flex", "team"].includes(currentPlanId);
  const effectiveAutoReplay = endpoints.filter(endpoint => canAutoReplay && endpoint.status !== "Paused" && getReplayPolicy(endpoint).enabled).length;

  // Team, Security, Billing & Support State
  const [inviteEmail, setInviteEmail] = useState('');
  const [inviteRole, setInviteRole] = useState('Developer');
  const [newKeyName, setNewKeyName] = useState('');
  const [flexCreditsChoice, setFlexCreditsChoice] = useState(50000);
  const desiredFlexCredits = Math.min(250000, Math.max(5000, Math.round(Number(flexCreditsChoice) || 25000)));
  const flexComputedPrice = (desiredFlexCredits * 2.99 / 25000).toFixed(2);
  const handlePurchaseFlexCredits = (event) => {
    event?.preventDefault();
    const record = {
      id: crypto.randomUUID(),
      date: new Date().toISOString().slice(0, 10),
      description: `Simulated Flex credit purchase (+${desiredFlexCredits.toLocaleString()})`,
      reference: 'Test Mode',
      amount: `$${flexComputedPrice}`,
      status: 'Active',
    };
    store.update(state => ({
      ...state,
      currentPlanId: 'flex',
      flexPurchasedBalance: (state.currentPlanId === 'flex' ? state.flexPurchasedBalance : 0) + desiredFlexCredits,
      billingRecords: [record, ...state.billingRecords],
    }));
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
    () => {
      const event = events.find(e => e.id === selectedEventId || sandboxEventId(e.id) === selectedEventId);
      return event ? { ...event, id: sandboxEventId(event.id) } : null;
    },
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
    if (!liveStreamActive || !activeProject || !endpoints.length || activeProject.id !== INITIAL_PROJECTS[0].id) return;
    const activeEndpoints = endpoints.filter(endpoint => endpoint.status !== "Paused");
    if (activeEndpoints.length === 0) return;
    const interval = setInterval(() => {
      const sampleTypes = [
        { source: 'Stripe', type: 'charge.succeeded', ep: activeEndpoints[0], code: 200, status: 'Delivered' },
        { source: 'Paystack', type: 'transfer.success', ep: activeEndpoints[0], code: 200, status: 'Delivered' },
        { source: 'GitHub', type: 'push', ep: activeEndpoints[1], code: 202, status: 'Delivered' },
        { source: 'Resend', type: 'email.delivered', ep: activeEndpoints[2], code: 200, status: 'Delivered' },
      ];
      const pick = sampleTypes[Math.floor(Math.random() * sampleTypes.length)];
      if (!pick.ep) return;
      const randId = `evt_test_${crypto.randomUUID()}`;
      const latency = 72 + Math.floor(Math.random() * 95);
      const newEvt = {
        id: randId,
        direction: 'Inbound -> Outbound',
        generated: true,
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
      setEvents(prev => prev.filter(event => event.generated).length >= 40 ? prev : [newEvt, ...prev]);
    }, 6500);
    return () => clearInterval(interval);
  }, [liveStreamActive, endpoints, activeProject, setEvents]);

  // Environment-aware event stream (Testing isolates mock data)
  const envScopedEvents = useMemo(() => {
    if (!isSandboxEnv) return events;
    return events.map((ev) => ({
      ...ev,
      id: sandboxEventId(ev.id),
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
  const replaySimulatedReceiver = (id, trigger) => {
    if (!canAutoReplay || !endpoints.some(endpoint => endpoint.id === id)) return;
    let count = 0;
    updateProject(current => {
      const priorTime = Math.max(Date.now(), current.replayClock ?? 0);
      const now = trigger === "scheduled" ? priorTime + 60_000 : priorTime;
      const statuses = { ...current.receiverOutcomes };
      if (trigger === "on-recovery") statuses[id] = 200;
      const next = simulateSandboxAutoReplay({
        events: current.events, destinations: current.endpoints.map(endpoint => ({ ...endpoint, autoReplay: getReplayPolicy(endpoint) })),
        projectId: activeProjectId, planId: currentPlanId, trigger, outcomes: { [id]: statuses[id] ?? 200 }, now,
      });
      count = next.attempts;
      return { ...current, receiverOutcomes: statuses, replayClock: now, events: next.events };
    });
    triggerToast(trigger === "scheduled" ? "Scheduled sweep simulated" : "Receiver recovery simulated",
      count ? `Recorded ${count} automatic ${count === 1 ? "replay attempt" : "replay attempts"}. No request was sent.`
        : (trigger === "scheduled" ? "Advanced the simulated clock one minute. No replay was due." : "Receiver marked healthy. No recovery-triggered replay was due."));
  };

  useEffect(() => {
    if (!activeProjectId || !canAutoReplay) return;
    const sweep = () => updateProject(current => {
      const now = Math.max(Date.now(), current.replayClock ?? 0);
      const result = simulateSandboxAutoReplay({
        events: current.events,
        destinations: current.endpoints.map(endpoint => ({ ...endpoint, autoReplay: getReplayPolicy(endpoint) })),
        projectId: activeProjectId,
        planId: currentPlanId,
        trigger: "scheduled",
        outcomes: current.receiverOutcomes ?? {},
        now,
      });
      return result.attempts > 0 ? { ...current, replayClock: now, events: result.events } : current;
    });
    const timer = window.setInterval(sweep, 60_000);
    return () => window.clearInterval(timer);
  }, [activeProjectId, canAutoReplay, currentPlanId, updateProject]);

  const handleUpdateAutoReplay = (id, patch) => {
    if (!canAutoReplay) return;
    setEndpoints(rows => rows.map(item => {
      if (item.id !== id) return item;
      const policy = { ...getReplayPolicy(item), ...patch, windowHours: 24 };
      if (typeof policy.enabled !== "boolean" || !["on-recovery", "scheduled"].includes(policy.mode) ||
          ![3, 5, 10].includes(policy.maxAttempts)) return item;
      return { ...item, autoReplay: policy };
    }));
  };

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
    const newId = `evt_test_${crypto.randomUUID()}`;
    const latency = httpCode === 200 ? 89 : 512;
    const recordedAt = new Date(Math.max(Date.now(), projectData.replayClock ?? 0)).toISOString();
    const recoveryPolicy = getReplayPolicy(dest);

    const simulatedSource = sources.find(source => source.id === testSource);
    const dispatched = {
      id: newId,
      direction: 'Test Studio',
      source: simulatedSource?.provider ?? testSource,
      sourceId: simulatedSource?.id,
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
      timestamp: recordedAt,
      ...(status === "Failed / DLQ" ? { terminalAt: recordedAt } : {}),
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
              : httpCode === 429 ? 'Test Studio — Simulated HTTP 429; normal retry pending'
              : recoveryPolicy.enabled && canAutoReplay
                ? `Test Studio — Simulated HTTP ${httpCode}; eligible for automatic replay`
                : `Test Studio — Simulated HTTP ${httpCode}; manual replay only`,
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

    updateProject(current => {
      const outcomes = { ...current.receiverOutcomes, [dest.id]: httpCode };
      const candidates = simulateSandboxAutoReplay({
        events: current.events,
        destinations: current.endpoints.map(endpoint => ({ ...endpoint, autoReplay: getReplayPolicy(endpoint) })),
        projectId: activeProjectId, planId: currentPlanId, trigger: "on-recovery", outcomes: { [dest.id]: httpCode },
        now: Date.parse(recordedAt),
      });
      return { ...current, receiverOutcomes: outcomes, events: [dispatched, ...candidates.events] };
    });
    setSelectedEventId(newId);
    triggerToast(
      `Test Event Dispatched (${httpCode})`,
      `Simulated ${testEventType} for ${dest.name}. No request was sent.`
    );
  };

  const simulateReplay = (original) => {
    const id = `evt_test_${crypto.randomUUID()}`;
    const now = new Date();
    return {
      ...original, id, parentEventId: sandboxEventId(original.id), generated: false,
      direction: 'Simulated replay', httpCode: 200, status: 'Delivered', latencyMs: 94,
      timestamp: now.toISOString(), relativeTime: 'just now',
      idempotencyKey: `idem_test_${crypto.randomUUID()}`,
      headers: { ...original.headers, 'X-HookStride-Event-Id': id, 'X-HookStride-Test': 'true' },
      attempts: [{ attempt: 1, timestamp: now.toTimeString().split(' ')[0], status: 200,
        durationMs: 94, note: 'Simulated replay. No request was sent.' }],
    };
  };

  const handleReplayEvent = (eventId) => {
    const original = events.find(event => sandboxEventId(event.id) === eventId || event.id === eventId);
    if (!original) return;
    const replayed = simulateReplay(original);
    setEvents(previous => [replayed, ...previous]);
    setSelectedEventId(replayed.id);
    triggerToast('Replay simulated', 'The original and the replay are both in Delivery Inspector. No request was sent.');
  };

  const canBulkReplay = currentPlanId === "flex" || currentPlanId === "team";
  const handleBulkReplay = () => {
    if (!canBulkReplay || !dlqEvents.length) return;
    const replays = dlqEvents.map(simulateReplay);
    setEvents(previous => [...replays, ...previous]);
    triggerToast('Bulk replay simulated', `Recorded ${replays.length} simulated replays. No requests were sent.`);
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
      id: `ep_test_${crypto.randomUUID()}`,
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
      autoReplay: canAutoReplay ? newDestinationAutoReplay : defaultReplayPolicy(),
    };
    setEndpoints((prev) => [...prev, created]);
    setNewDestName('');
    setNewDestUrl('');
    setShowAddDestModal(false);
    setNewDestinationAutoReplay(defaultReplayPolicy(true));
    triggerToast('Test destination registered', `"${created.name}" saved with ${created.autoReplay.enabled ? "Auto-Replay enabled" : "manual replay only"}.`);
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
    store.update(state => ({
      ...state,
      projects: [...state.projects, created],
      activeProjectId: created.id,
    }));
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
    store.update(state => {
      const projects = state.projects.filter(project => project.id !== id);
      const projectData = { ...state.projectData };
      delete projectData[id];
      return {
        ...state,
        projects,
        projectData,
        activeProjectId: state.activeProjectId === id ? projects[0]?.id ?? null : state.activeProjectId,
      };
    });
    setSelectedEventId(null);
    setProjectToDelete(null);
    setDeleteConfirmSlug('');
    if (!remaining.length) setActiveNav('overview');
    triggerToast('Test project deleted', 'Only mock data was removed.');
  };

  const handleExportLogs = (format) => {
    const csvCell = (value) => {
      let text = String(value ?? "");
      if (/^[\s]*[=+@-]/.test(text)) text = "'" + text;
      return '"' + text.replaceAll('"', '""') + '"';
    };
    const csv = () => [
      ["Event ID", "Event type", "Destination", "Status", "HTTP", "Attempts"].join(","),
      ...filteredEvents.map(event => [event.id, event.eventType, event.destinationName, event.status,
        event.httpCode, event.attempts.length].map(csvCell).join(",")),
    ].join("\n");
    const blob = new Blob([format === "csv" ? csv() : JSON.stringify(filteredEvents, null, 2)],
      { type: format === "csv" ? "text/csv" : "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `hookstride-test-logs-${activeProject.slug}.${format === "csv" ? "csv" : "json"}`;
    link.click();
    URL.revokeObjectURL(url);
    triggerToast('Logs Exported', `Exported ${filteredEvents.length} filtered Test Mode log records.`);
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
        { id: 'dlq', label: 'DLQ & Auto-Replay', icon: AlertTriangle, badge: dlqEvents.length > 0 ? `${dlqEvents.length}` : null },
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
        { id: 'analytics', label: 'Analytics', icon: ChartNoAxesColumn },
        { id: 'alerts', label: 'Alerts & Issues', icon: Bell, badge: issues.filter((i) => !i.muted).length || null },
        { id: 'support', label: 'Support & Docs', icon: LifeBuoy },
      ],
    },
    {
      label: 'Administration',
      items: [
        { id: 'projects', label: 'Projects', icon: FolderKanban },
        { id: 'project-settings', label: 'Project settings', icon: Key },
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
    analytics: 'Delivery Analytics',
    support: 'AI Troubleshooting & Support Tickets',
    projects: 'Project Management & Provisioning',
    'project-settings': 'Project Settings',
    workspace: 'Workspace Settings & Collaborators',
    security: 'Scoped API Keys, MFA & Platform Security',
    billing: 'Billing, Prepaid Credits & Plan Quota',
    account: 'Account Settings',
  };

  const [telemetry, setTelemetry] = useState(() => ({ now: 0 }));
  useEffect(() => {
    const tick = () => setTelemetry({ now: Date.now() });
    const timer = setInterval(tick, 30_000);
    const first = setTimeout(tick, 0);
    return () => { clearInterval(timer); clearTimeout(first); };
  }, []);
  const latestTimestamp = events.reduce((latest, event) => Math.max(latest, Date.parse(event.timestamp) || 0), telemetry.now);
  const trafficSeries = sandboxOutcomeSeries(events, timeWindow, latestTimestamp);
  const headlineMetrics = sandboxHeadlineMetrics(events, latestTimestamp);
  const showNoProjectEmptyState = !activeProject && !['projects', 'workspace', 'billing', 'support', 'account'].includes(activeNav);

  return (
    <div className="hs-sandbox-frame min-h-screen lg:h-screen lg:overflow-hidden bg-[var(--console-canvas)] text-[var(--console-text)] flex flex-col lg:flex-row font-sans selection:bg-indigo-500/30 selection:text-indigo-200">
      {/* MODULAR LEFT SIDEBAR (Static + Independent Scroll on Desktop, Slide-Over Drawer on Mobile) */}
      <DashboardSidebar
        currentPlan={currentPlan}
        workspaceName={workspace.name}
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
              className="hs-console-account hidden items-center text-xs sm:inline-flex">
              <UserCog size={14} aria-hidden="true" /><span>Demo account</span>
            </button>
            <ThemeToggle className="console-theme-toggle" />
            <a className="hs-console-docs" href="/docs">API docs <ExternalLink size={13} aria-hidden="true" /></a>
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
          {!snapshot.persistent && <p role="status" className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-200">
            Browser storage is unavailable. Test Mode changes may not be saved if you leave this page.
          </p>}
          {showNoProjectEmptyState && <DashboardNoProjects
            onCreate={() => setShowCreateProjectModal(true)}
            onManage={() => setActiveNav('projects')}
          />}
          {/* 1. OVERVIEW VIEW */}
          {!showNoProjectEmptyState && activeNav === 'overview' && (
            <DeliveryOverviewSection
              timeWindow={timeWindow}
              setTimeWindow={setTimeWindow}
              trafficSeries={trafficSeries}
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
              headlineMetrics={headlineMetrics}
              canAutoReplay={canAutoReplay}
            />
          )}

          {!showNoProjectEmptyState && activeNav === 'analytics' && <SandboxAnalytics
            buckets={trafficSeries} range={timeWindow} onChange={setTimeWindow} onInspect={() => setActiveNav('logs')} />}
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
              onSelectEvent={openLog}
              onReplayEvent={handleReplayEvent}
            />
          )}

          {/* 3. DEAD LETTER QUEUE & OUTAGE RECOVERY VIEW */}
          {!showNoProjectEmptyState && activeNav === 'dlq' && <SandboxDlq
              setSelectedEventId={setSelectedEventId}
              dlqEvents={dlqEvents}
              handleReplayEvent={handleReplayEvent}
              handleBulkReplay={handleBulkReplay}
              canBulkReplay={canBulkReplay}
              endpoints={endpoints}
              canAutoReplay={canAutoReplay}
              onConfigurePolicies={() => setActiveNav('destinations')}
             />}

          {/* 4. INTERACTIVE TEST WEBHOOK STUDIO VIEW */}
          {!showNoProjectEmptyState && activeNav === 'test-studio' && <SandboxTestStudio key={activeProject.id}
              endpoints={endpoints}
              sources={sources}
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
              events={events}
              onSelectEvent={setSelectedEventId}
              onOpenRouting={() => setActiveNav('routing')}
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
              events={events}
              onUpdateDestination={(id, patch) => setEndpoints(rows => rows.map(row => row.id === id ? { ...row, ...patch } : row))}
              onDeleteDestination={(id, confirmationName) => updateProject((current) => {
                const destination = current.endpoints.find(row => row.id === id);
                if (!destination || destination.name !== confirmationName) return current;
                return { ...current, endpoints: current.endpoints.filter(row => row.id !== id),
                  connections: current.connections.filter(row => row.destinationId !== id) };
              })}
              revealedSecrets={revealedSecrets}
              setRevealedSecrets={setRevealedSecrets}
              setShowAddDestModal={setShowAddDestModal}
              currentPlan={currentPlan}
              triggerToast={triggerToast}
              canAutoReplay={canAutoReplay}
              onUpdateAutoReplay={handleUpdateAutoReplay}
              onSimulateRecovery={(id) => replaySimulatedReceiver(id, "on-recovery")}
              onRunScheduledSweep={(id) => replaySimulatedReceiver(id, "scheduled")}
              onTestDestination={(id) => { setTestDestId(id); setActiveNav('test-studio'); }}
              handleToggleEndpoint={handleToggleEndpoint}
              handleRotateEndpointSecret={handleRotateEndpointSecret}
             />}

          {/* ----------------------------------------------------------------- */}
          {/* 7. ROUTING & INTERACTIVE TRANSFORMATION STUDIO                    */}
          {/* ----------------------------------------------------------------- */}
          {!showNoProjectEmptyState && activeNav === 'routing' && <>
            <SandboxConnectionManager connections={connections} sources={sources} endpoints={endpoints}
              transformMode={transformEnvelopeMode}
              addConnection={(connection) => updateProject('connections', rows => [connection, ...rows])}
              setConnectionEnabled={(id, enabled) => updateProject('connections', rows => rows.map(row => row.id === id ? { ...row, enabled } : row))}
              removeConnection={(id) => updateProject('connections', rows => rows.filter(row => row.id !== id))}
            />
            <SandboxRouting
              transformInputJson={transformInputJson}
              setTransformInputJson={setTransformInputJson}
              transformEnvelopeMode={transformEnvelopeMode}
              setTransformEnvelopeMode={setTransformEnvelopeMode}
              transformTopicRename={transformTopicRename}
              setTransformTopicRename={setTransformTopicRename}
              transformedOutputPreview={transformedOutputPreview}
             />
          </>}

          {/* ----------------------------------------------------------------- */}
          {/* 8. INTERACTIVE CUSTOMER-FACING WEBHOOK PORTAL                     */}
          {/* ----------------------------------------------------------------- */}
          {!showNoProjectEmptyState && activeNav === 'portal' && <CustomerPortalUnavailable />}

          {/* ----------------------------------------------------------------- */}
          {/* 9. ALERTS & NOTIFICATION CHANNELS VIEW                            */}
          {/* ----------------------------------------------------------------- */}
          {!showNoProjectEmptyState && activeNav === 'alerts' && <SandboxAlerts
              issues={issues}
              alertActivity={projectData.alertActivity ?? []}
              onSimulateAlert={(activity) => updateProject('alertActivity', (rows = []) => [activity, ...rows].slice(0, 100))}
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
              autoReplayEnabledCount={effectiveAutoReplay}
              destinationCount={endpoints.length}
              events={events}
              tickets={snapshot.state.supportTickets ?? []}
              onCreateTicket={(ticket) => setSandboxField('supportTickets', (tickets = []) => [ticket, ...tickets].slice(0, 100))}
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
          {!showNoProjectEmptyState && ['security', 'project-settings'].includes(activeNav) &&
            <SandboxProjectSettings key={activeProject.id + activeNav}
              project={activeProject} team={teamMembers} metrics={headlineMetrics}
              initialTab={activeNav === 'security' ? 'keys' : 'general'}
              onRename={(name) => setSandboxField('projects', (current) => current.map(project =>
                project.id === activeProject.id ? { ...project, name } : project))}
              onOpenWorkspace={() => setActiveNav('workspace')}
              recovery={Boolean(projectData.simulatedRecovery)}
              onUpdateRecovery={(enabled) => updateProject('simulatedRecovery', enabled)}
              canConfigureRecovery={canBulkReplay}
              apiKeysPanel={<SandboxSecurity
              apiKeys={apiKeys}
              setApiKeys={setApiKeys}
              newKeyName={newKeyName}
              setNewKeyName={setNewKeyName}
              mfaEnabled={mfaEnabled}
              setMfaEnabled={setMfaEnabled}
              activeProject={activeProject}
              triggerToast={triggerToast}
             />} />}

          {/* ----------------------------------------------------------------- */}
          {/* 14. BILLING & QUOTA VIEW                                          */}
          {/* ----------------------------------------------------------------- */}
          {activeNav === 'account' && <SandboxAccount mfaEnabled={mfaEnabled} setMfaEnabled={setMfaEnabled}
              controlTokens={snapshot.state.controlTokens ?? []}
              setControlTokens={(updater) => setSandboxField('controlTokens', (values = []) => updater(values))}
              triggerToast={triggerToast} />}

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
        initialAttempt={attemptSelection?.eventId === selectedEvent?.id ? attemptSelection?.attempt : undefined}
        copiedId={copiedId}
        onCopy={copyToClipboard}
        onReplay={handleReplayEvent}
        onClose={() => { setSelectedEventId(null); setAttemptSelection(null); }}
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
              canAutoReplay={canAutoReplay}
              newDestinationAutoReplay={newDestinationAutoReplay}
              setNewDestinationAutoReplay={setNewDestinationAutoReplay}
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
