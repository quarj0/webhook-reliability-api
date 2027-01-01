/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useLiveInventory, useLiveResources, liveRequest, liveEventRecord } from './live-dashboard-api';
import { useDeliveryStream } from './use-delivery-stream';
import { useLiveDeadLetterQueue } from './use-live-dead-letter-queue';
import { INITIAL_USER_ACCOUNT, INITIAL_WORKSPACE, INITIAL_PROJECTS, INITIAL_ENDPOINTS,
  INITIAL_SOURCES, INITIAL_CONNECTIONS, INITIAL_ISSUES, INITIAL_EVENTS,
  INITIAL_TEAM,
} from './dashboard-preview-data';
import { usePersistentState, useScopedList, useScopedValue } from './use-preview-state';
import { useLiveAccount, sessionDisplay } from './use-live-account';
import { accountProfileDisplay, publicAccountId } from '@/lib/account-profile';

export function useDashboardState({ inventory, resourceCache, activeEnvironment, authenticated, live, activeNav, sectionId = activeNav, previewBilling, productionProject, setProductionProject }) {
  const INITIAL_SCOPE = 'Testing:' + INITIAL_PROJECTS[0].id;
  const localInventory = useLiveInventory(!inventory && authenticated, authenticated && activeEnvironment === "Testing");
  const liveInventory = inventory ?? localInventory;
  const accountRead = useLiveAccount(authenticated && activeNav === 'account');
  const [projectSaving, setProjectSaving] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [probingRoute, setProbingRoute] = useState(false);
  const [storageError, setStorageError] = useState(false);
  useEffect(() => {
    const notify = () => setStorageError(true);
    window.addEventListener("hookstride-preview-storage-error", notify);
    return () =>
      window.removeEventListener("hookstride-preview-storage-error", notify);
  }, []);

  const isSandboxEnv = activeEnvironment === "Testing";
  // Mock seeds exist solely for unauthenticated preview tours. The signed-in
  // Testing workspace must not even initialize demo datasets in memory.
  const previewSandbox = !authenticated && isSandboxEnv;

  // User Account Management State
  const [previewUserAccount, setUserAccount] = usePersistentState(
    activeEnvironment,
    "account",
    previewSandbox
      ? INITIAL_USER_ACCOUNT
      : {
          id: "preview_account",
          fullName: "Preview account",
          email: "preview@example.invalid",
          pendingEmail: "",
          authProvider: "Not connected",
          createdAt: "—",
          activeSessions: [],
        },
  );
  const inventoryActor = publicAccountId(liveInventory.account);
  const detailActor = publicAccountId(accountRead.user);
  const inventoryVerified = liveInventory.status === "ready";
  const mismatchedAccount = Boolean(activeNav === "account" && inventoryVerified && accountRead.user &&
    (inventoryActor || detailActor) && inventoryActor !== detailActor);
  const mismatchKey = mismatchedAccount ? inventoryActor + ":" + detailActor : "";
  const [unverifiedActor, setUnverifiedActor] = useState("");
  // A later inventory receipt can reveal a changed account. Never keep profile
  // or active-session data from the previous actor visible while it refreshes.
  if (unverifiedActor && (!authenticated || activeNav !== "account" ||
      (inventoryActor && inventoryActor === detailActor))) {
    setUnverifiedActor("");
  } else if (mismatchedAccount && unverifiedActor !== mismatchKey) {
    setUnverifiedActor(mismatchKey);
  }
  const refreshInventory = liveInventory.refresh;
  const refreshAccount = accountRead.refresh;
  useEffect(() => {
    if (!unverifiedActor) return;
    refreshInventory();
    refreshAccount();
  }, [unverifiedActor, refreshInventory, refreshAccount]);
  const identityConflict = activeNav === "account" && (mismatchedAccount || Boolean(unverifiedActor));
  const accountAwaitingInventory = authenticated && activeNav === "account" && !inventoryVerified;
  const liveAccount = identityConflict || accountAwaitingInventory ? { ...accountRead, user: null, sessions: null,
    nextPage: null, capabilities: { profile: false, deletion: false, emailChange: false },
    refresh: () => { liveInventory.refresh(); accountRead.refresh(); },
    loading: !accountRead.identityDenied && (accountAwaitingInventory
      ? liveInventory.status === "loading" : (!mismatchedAccount || unverifiedActor !== mismatchKey || accountRead.loading)),
    error: accountRead.identityDenied ? accountRead.error : accountAwaitingInventory
      ? liveInventory.error || "Verifying account identity." : "Account identity changed. Refresh to verify this session." } : accountRead;
  const accountIdentityDenied = activeNav === "account" && liveAccount.identityDenied;
  const accountUser = activeNav === "account" && !accountIdentityDenied ? liveAccount.user : null;
  const verifiedInventoryAccount = identityConflict || accountAwaitingInventory || accountIdentityDenied
    ? { id: null, public_id: null, fullName: "Account", email: "", authProvider: "—", createdAt: "—" }
    : liveInventory.account;
  const userAccount = authenticated
    ? {
        ...verifiedInventoryAccount,
        ...(accountUser ? {
          email: accountUser.email,
          fullName: [accountUser.first_name, accountUser.last_name].filter(Boolean).join(' ') || accountUser.email,
        } : {}),
        id: publicAccountId(accountUser) || publicAccountId(verifiedInventoryAccount),
        activeSessions: (activeNav !== "account" || identityConflict || accountIdentityDenied ? [] : liveAccount.sessions ?? []).map(sessionDisplay),
        pendingEmail: "",
        ...(accountUser ? accountProfileDisplay(accountUser) : {}),
      }
    : previewUserAccount;
  const [profileNameInput, setProfileNameInput] = useState(
    userAccount.fullName,
  );
  const [newEmailInput, setNewEmailInput] = useState("");
  const [emailVerifyCode, setEmailVerifyCode] = useState("");
  const [previewEmailChallenge, setPreviewEmailChallenge] = useState(null);
  const [showDeleteAccountModal, setShowDeleteAccountModal] = useState(false);
  const [deleteAccountConfirmText, setDeleteAccountConfirmText] = useState("");
  const [previewAccountDeleted, setAccountDeletedScreen] = usePersistentState(
    activeEnvironment,
    "account-deleted",
    false,
  );
  const accountDeletedScreen = !authenticated && previewAccountDeleted;

  // Workspace & Project State
  const [workspace, setWorkspace] = usePersistentState(
    activeEnvironment,
    "workspace",
    previewSandbox
      ? INITIAL_WORKSPACE
      : {
          id: "preview_workspace",
          name: "Workspace",
          slug: "workspace",
          dataPlaneStatus: "Not connected",
          tenantIsolation: "Preview",
        },
  );
  const [workspaceNameInput, setWorkspaceNameInput] = useState(workspace.name);
  const [previewProjects, setProjects] = usePersistentState(
    activeEnvironment,
    "projects",
    previewSandbox
      ? INITIAL_PROJECTS.map((p) => ({ ...p, environment: "Testing" }))
      : [],
  );
  const projects = live ? liveInventory.projects : previewProjects;
  const [previewAccountUsage, setAccountUsage] = usePersistentState(
    activeEnvironment,
    "account-usage",
    projects.reduce((sum, p) => sum + (p.eventsThisPeriod || 0), 0),
  );
  const [localProjectId, setLocalProjectId] = usePersistentState(
    activeEnvironment,
    "selected-project",
    previewSandbox ? INITIAL_PROJECTS[0].id : "",
  );
  const storedProjectId = live ? productionProject ?? localProjectId : localProjectId;
  const setActiveProjectId = live ? setProductionProject ?? setLocalProjectId : setLocalProjectId;
  const activeProjectId = projects.some((p) => p.id === storedProjectId)
    ? storedProjectId
    : projects[0]?.id || "";
  // The only secret-action login return hint is a canonical project ID.
  // Consume it once, only after the new authenticated inventory establishes scope.
  useEffect(() => {
    if (!live || sectionId !== "destinations" || liveInventory.status !== "ready") return;
    const url = new URL(window.location.href);
    const project = url.searchParams.get("destination_project");
    if (!project) return;
    if (/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(project) &&
        liveInventory.projects.some(item => item.id === project)) setActiveProjectId(project);
    url.searchParams.delete("destination_project");
    window.history.replaceState(null, "", url);
  }, [live, sectionId, liveInventory.status, liveInventory.projects, setActiveProjectId]);
  const [showCreateProjectModal, setShowCreateProjectModal] = useState(false);
  const [newProjectName, setNewProjectName] = useState("");
  const [projectToDelete, setProjectToDelete] = useState(null);
  const [deleteConfirmSlug, setDeleteConfirmSlug] = useState("");

  // Per-project, per-environment resources; no shared event or destination arrays.
  const scope = activeEnvironment + ":" + activeProjectId;
  const resourceProject = liveInventory.projects.find(p => p.id === activeProjectId);
  const volatileView = useId();
  const actor = publicAccountId(liveInventory.account);
  const projectBoundary = !identityConflict && liveInventory.status === "ready" && resourceProject?.accountId
    ? [resourceProject.accountId, activeEnvironment, resourceProject.role] : null;
  // A pre-cutover server can still authorize scoped reads. Its missing public
  // actor must never become a durable retry identity or share a page cache.
  const durableIdentity = actor && projectBoundary ? JSON.stringify([actor, ...projectBoundary]) : "";
  const resourceIdentity = durableIdentity || (projectBoundary
    ? JSON.stringify(["view-only", volatileView, activeNav, ...projectBoundary]) : "");
  const [sourceQuery, setSourceQuery] = useState("");
  const [sourceProviderFilter, setSourceProviderFilter] = useState("All");
  const [sourceStatusFilter, setSourceStatusFilter] = useState("All");
  const [sourceSortBy, setSourceSortBy] = useState("volume");
  const [sourcePage, setSourcePage] = useState(1);
  const SOURCES_PER_PAGE = 12;
  const [debouncedSourceQuery, setDebouncedSourceQuery] = useState(sourceQuery);
  useEffect(() => {
    const timer=setTimeout(()=>setDebouncedSourceQuery(sourceQuery),250);
    return ()=>clearTimeout(timer);
  },[sourceQuery]);
  const sourceSelection = useMemo(() => ({
    page: sourcePage, limit: SOURCES_PER_PAGE, q: debouncedSourceQuery,
    provider: sourceProviderFilter, status: sourceStatusFilter, sort: sourceSortBy,
  }), [sourcePage, debouncedSourceQuery, sourceProviderFilter, sourceStatusFilter, sourceSortBy]);
  const [selectedDelivery,setSelectedDelivery]=useState(null);
  const inspectingDelivery=selectedDelivery?.scope===JSON.stringify([resourceIdentity,activeProjectId]);
  const liveResources = useLiveResources(live, activeProjectId, activeNav, resourceIdentity, durableIdentity, sourceSelection, resourceCache, inspectingDelivery);
  const deadLetterQueue = useLiveDeadLetterQueue(live, resourceIdentity, activeProjectId, activeNav, liveResources.revision);
  const discardDeniedQueueHistory=liveResources.discardHistory;
  useEffect(()=>{
    if(deadLetterQueue.denied)discardDeniedQueueHistory();
  },[deadLetterQueue.denied,discardDeniedQueueHistory]);
  const [previewSources, setSources, clearSources, sourceRecords] =
    useScopedList(
      scope,
      "sources",
      previewSandbox ? { [INITIAL_SCOPE]: INITIAL_SOURCES } : {},
    );
  const [previewEndpoints, setEndpoints, clearEndpoints, destinationRecords] =
    useScopedList(
      scope,
      "destinations",
      previewSandbox ? { [INITIAL_SCOPE]: INITIAL_ENDPOINTS } : {},
    );
  const [previewConnections, setConnections, clearConnections] = useScopedList(
    scope,
    "connections",
    previewSandbox
      ? {
          [INITIAL_SCOPE]: INITIAL_CONNECTIONS.map((c) => ({
            ...c,
            sourceId: INITIAL_SOURCES.find((src) => src.name === c.sourceName)
              ?.id,
            destinationId: INITIAL_ENDPOINTS.find(
              (ep) => ep.name === c.destinationName,
            )?.id,
          })),
        }
      : {},
  );
  const rawSources = live ? liveResources.sources : previewSources;
  const connections = live ? liveResources.connections : previewConnections;
  const secretMemoryScope = live && sectionId === "destinations" && durableIdentity && liveResources.destinationPhase === "ready"
    ? JSON.stringify([scope,durableIdentity]) : "";
  const [secretMemory, setSecretMemory] = useState({scope:"", values:{}});
  if (secretMemory.scope !== secretMemoryScope)
    setSecretMemory({scope:secretMemoryScope, values:{}});
  const liveSecrets = secretMemory.scope === secretMemoryScope && secretMemoryScope ? secretMemory.values : {};
  const setLiveSecrets = (next) => setSecretMemory(prev => prev.scope === secretMemoryScope
    ? {scope:prev.scope, values:typeof next === "function" ? next(prev.values) : next}
    : prev);
  const activeScopeRef = useRef(scope);
  useEffect(() => {
    activeScopeRef.current = scope;
  }, [scope]);
  const endpoints = useMemo(
    () =>
      live
        ? liveResources.destinations.map((ep) => ({
            ...ep,
            secret: liveSecrets[activeProjectId]?.[ep.id] || "",
          }))
        : previewEndpoints,
    [
      live,
      liveResources.destinations,
      liveSecrets,
      previewEndpoints,
      activeProjectId,
    ],
  );
  const sources = useMemo(
    () =>
      live ? rawSources : rawSources.map((src) => ({
        ...src,
        connectedDestinations: new Set(
          connections
            .filter((c) => c.sourceId === src.id)
            .map((c) => c.destinationId),
        ).size,
      })),
    [live, rawSources, connections],
  );
  const [issues, setIssues, clearIssues] = useScopedList(
    scope,
    "issues",
    previewSandbox ? { [INITIAL_SCOPE]: INITIAL_ISSUES } : {},
  );
  const [alertChannels, setAlertChannels, clearAlertChannels] = useScopedList(
    scope,
    "alert-channels",
    previewSandbox
      ? {
          [INITIAL_SCOPE]: [
            {
              id: "alert_email",
              type: "email",
              target: INITIAL_USER_ACCOUNT.email,
              enabled: true,
              failure: true,
              recovery: true,
            },
            {
              id: "alert_slack",
              type: "slack",
              target: "#webhook-alerts",
              enabled: true,
              failure: true,
              recovery: true,
            },
            {
              id: "alert_webhook",
              type: "webhook",
              target: "https://ops.example.invalid/incidents",
              enabled: true,
              failure: true,
              recovery: true,
            },
          ],
        }
      : {},
  );
  const [supportTickets, setSupportTickets] = usePersistentState(
    activeEnvironment,
    "support-tickets",
    [],
  );
  const [previewEvents, setEvents, clearEvents] = useScopedList(
    scope,
    "events",
    previewSandbox ? { [INITIAL_SCOPE]: INITIAL_EVENTS } : {},
  );

  // Overview Telemetry Window & Stream
  const [timeWindow, setTimeWindow] = useState("24h");
  const [previewStreamActive, setPreviewStreamActive, clearStreamActive] =
    useScopedValue(scope, "project-stream-active", true);
  // Production state is intentionally in-memory and scoped to the project, not
  // the disabled preview-storage setter. Pausing never pauses event delivery.
  const [productionStreams,setProductionStreams]=useState<Record<string,boolean>>({});
  const liveStreamActive=live?(productionStreams[scope]??true):previewStreamActive;
  const setLiveStreamActive=(update:boolean|((v:boolean)=>boolean))=>{
    if(!live){setPreviewStreamActive(update);return;}
    setProductionStreams(prev=>({...prev,[scope]:typeof update==='function'?update(prev[scope]??true):update}));
  };
  // Delivery Inspector State
  const [logQuery, setLogQuery] = useState("");
  const [logSearchScope, setLogSearchScope] = useState("all");
  const [logStatusFilter, setLogStatusFilter] = useState("All");
  const [logHttpClassFilter, setLogHttpClassFilter] = useState("All");
  const [logSourceFilter, setLogSourceFilter] = useState("All");
  const [logRange,setLogRange]=useState({from:"",to:"",preset:"all"});
  const [logDestinationFilter, setLogDestinationFilter] = useState("All");

  // Keep every query in the exact authenticated project/environment/actor.
  // A filter or scope change never presents previous-query data, and an
  // unsupported raw-content scope is not treated as "no matching records".
  const searchParams = new URLSearchParams({section:"logs", project:activeProjectId});
  const query = logQuery.trim();
  const status = {
    "Delivered":"delivered","Failed / DLQ":"failed","Pending":"pending","Delivering":"delivering",
    "Held for credits":"held_for_credits","Expired awaiting credits":"expired_for_credits",
  }[logStatusFilter];
  const responseScope=logSearchScope==="response";
  const responseCode=responseScope && /^[1-5]\d\d$/.test(query)?Number(query):null;
  const incompatibleHTTP=responseCode!==null && (
    (logHttpClassFilter==="429" && responseCode!==429) ||
    (logHttpClassFilter==="2xx" && Math.floor(responseCode/100)!==2) ||
    (logHttpClassFilter==="5xx" && Math.floor(responseCode/100)!==5)
  );
  const unsupportedSearch = live && Boolean(query) && (
    !["all","response"].includes(logSearchScope) ||
    (responseScope && responseCode===null) || incompatibleHTTP
  );
  if (responseScope && responseCode!==null) searchParams.set("http_status",String(responseCode));
  else if (query) searchParams.set("q", query);
  if(status) searchParams.set("status",status);
  if(["api","incoming","replay"].includes(logSourceFilter))searchParams.set("origin",logSourceFilter);
  if(logDestinationFilter!=="All")searchParams.set("endpoint",logDestinationFilter);
  if(responseCode===null){
    if(logHttpClassFilter==="429")searchParams.set("http_status","429");
    else if(["2xx","5xx"].includes(logHttpClassFilter))searchParams.set("http_class",logHttpClassFilter);
  }
  if(logRange.from) searchParams.set("from_date",logRange.from);
  if(logRange.to) searchParams.set("to_date",logRange.to);
  const exportParams = new URLSearchParams(searchParams);
  exportParams.delete("section");
  exportParams.delete("project");
  exportParams.set("export_type","json");
  const [logPageSize,setStoredLogPageSize]=useState(20);
  const searchKey = JSON.stringify([resourceIdentity,searchParams.toString(),logSearchScope,logPageSize]);
  const [savedLogPage,setSavedLogPage]=useState({key:"",page:1});
  const logPage=savedLogPage.key===searchKey?savedLogPage.page:1;
  const setLogPageSize=(size:number)=>{
    if(![5,10,20,50,100].includes(size))return;
    setSavedLogPage({key:"",page:1});
    setStoredLogPageSize(size);
  };
  const setLogPage=(value:number)=>setSavedLogPage({key:searchKey,page:Math.max(1,value)});
  const useServerHistory=Boolean(live && activeNav==="logs" && resourceIdentity && activeProjectId);
  const historyKey=searchKey+":"+logPage;
  searchParams.set("page",String(logPage));
  searchParams.set("page_size",String(logPageSize));
  const searchURL="/api/dashboard/live?"+searchParams.toString();
  const [retainedSearch,setRetainedSearch]=useState(null);
  const discardHistory = liveResources.discardHistory;
  if (liveResources.historyDenied && retainedSearch) setRetainedSearch(null);
  const matchedHistory=!liveResources.historyDenied&&retainedSearch?.key===historyKey?retainedSearch:null;
  const lastScheduledSearch=useRef(null);
  // A paused stream cancels background debounce/fetch. Explicit filters are
  // still usable while paused; unrelated resource renders never invalidate
  // this retained query. Only a genuine history revision can refresh it.
  const streamHistoryRevision=liveStreamActive?liveResources.historyRevision:null;
  useEffect(()=>{
    if(!useServerHistory || unsupportedSearch || liveResources.historyDenied){
      lastScheduledSearch.current=null;
      return;
    }
    const prior=lastScheduledSearch.current;
    const explicit=prior?.key!==historyKey || !matchedHistory;
    if(!explicit && (!liveStreamActive || prior?.revision===streamHistoryRevision))return;
    lastScheduledSearch.current={key:historyKey,revision:streamHistoryRevision};
    const controller=new AbortController();
    const timer=setTimeout(()=>{
      liveRequest(searchURL,{signal:controller.signal}).then(data=>{
        if(controller.signal.aborted)return;
        if(!Array.isArray(data?.results)||!Number.isSafeInteger(data.count)||data.count<0)throw Error("Invalid history receipt");
        setRetainedSearch({key:historyKey,events:data.results.map(ev=>liveEventRecord(ev)),count:data.count,hasNext:data.hasNext===true,hasPrevious:data.hasPrevious===true});
      }).catch(error=>{
        if(controller.signal.aborted)return;
        if([401,403,404,410].includes(error?.status)){
          // A directly denied retained query revokes the same scoped history
          // view even when SSE is paused. Clear the base list and open drawer.
          discardHistory();
          setRetainedSearch(null);
          if(error.status===401)window.location.replace("/login");
          return;
        }
        setRetainedSearch({key:historyKey,error:true,events:[],count:null});
      });
    },250);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[useServerHistory,unsupportedSearch,searchURL,historyKey,liveStreamActive,streamHistoryRevision,liveResources.historyDenied,discardHistory,matchedHistory]);
  const liveSearchState=live&&activeNav==="logs"?{
    exportURL:"/api/projects/"+encodeURIComponent(activeProjectId)+"/events/export?"+exportParams,
    loading:!useServerHistory && liveResources.historyPhase==="loading",
    page:logPage, pageSize:logPageSize, count:useServerHistory?matchedHistory?.count??null:liveResources.eventCount,
    hasNext:useServerHistory?matchedHistory?.hasNext===true:(liveResources.eventCount??0)>liveResources.events.length,
    hasPrevious:useServerHistory&&matchedHistory?.hasPrevious===true,
    notice:liveResources.historyDenied?"Live access expired or unavailable.":unsupportedSearch?(incompatibleHTTP?"The exact status conflicts with the HTTP filter. Adjust the filter.":responseScope?"Enter an exact HTTP status between 100 and 599.":"This content scope is not available in live history. Choose metadata or exact HTTP status."):
      useServerHistory&&!matchedHistory?"Searching retained events…":matchedHistory?.error&&useServerHistory?"Could not read retained events. Try again.":null,
  }:null;
  const events = live ? activeNav === "dlq" ? deadLetterQueue.events :
    useServerHistory ? (unsupportedSearch||liveResources.historyDenied?[]:matchedHistory?.events??[]) : liveResources.events : previewEvents;

  // Bind a selected drawer and its retained payload to the same authenticated
  // actor/role, project and mode as the list. SSE denial invalidates both
  // immediately, even if a detail request is still in flight.
  const detailScope=live
    ? resourceIdentity&&activeProjectId&&!liveResources.historyDenied&&
      !(activeNav==="dlq" && deadLetterQueue.phase==="unavailable")?JSON.stringify([resourceIdentity,activeProjectId]):""
    : "preview:"+scope;
  const selectedEventId=detailScope&&selectedDelivery?.scope===detailScope?selectedDelivery.id:null;
  const setSelectedEventId=(id)=>setSelectedDelivery(detailScope&&id?{scope:detailScope,id}:null);
  const [storedEventDetail, setLiveEventDetail] = useState(null);
  const liveEventDetail=live&&detailScope&&storedEventDetail?.scope===detailScope&&
    storedEventDetail?.id===selectedEventId?storedEventDetail:null;
  // Drop the previous selection before rendering a different project or
  // reopening a drawer. A late receipt cannot revive a revoked detail.
  if (selectedDelivery && selectedDelivery.scope !== detailScope) setSelectedDelivery(null);
  if (storedEventDetail && !liveEventDetail) setLiveEventDetail(null);
  useEffect(() => {
    if (!live || !detailScope || !activeProjectId || !selectedEventId) return;
    const controller = new AbortController();
    liveRequest(
      "/api/dashboard/live?" +
        new URLSearchParams({
          section: "event-detail",
          project: activeProjectId,
          event: selectedEventId,
        }),
      { signal: controller.signal },
    )
      .then((data) => {
        if (!controller.signal.aborted && data?.event?.id === selectedEventId)
          setLiveEventDetail({
            scope: detailScope,
            project: activeProjectId,
            id: selectedEventId,
            record: liveEventRecord(data.event, data),
          });
      })
      .catch(() => {
        if (!controller.signal.aborted) setLiveEventDetail(null);
      });
    return () => controller.abort();
  }, [live, detailScope, activeProjectId, selectedEventId]);

  // Inbound Sources High-Scale Filtering, View Mode & Pagination
  const [sourceViewMode, setSourceViewMode] = useState("table");
  const [showAddSourceModal, setShowAddSourceModal] = useState(false);
  const [resourceEdit, setResourceEdit] = useState(null);
  const [resourceDelete, setResourceDelete] = useState(null);
  const [newSourceName, setNewSourceName] = useState("");
  const [newSourceProvider, setNewSourceProvider] = useState("Stripe");


  const deliveryStreamStatus=useDeliveryStream(
    live && liveStreamActive && liveResources.historySettled && (activeNav==='overview'||activeNav==='logs'),
    activeProjectId,liveResources.refreshEvents,liveResources.discardHistory,
  );

  // Interactive Test Webhook Studio State
  const [savedTestDestId, setTestDestId, clearTestDestination] = useScopedValue(
    scope,
    "project-studio-destination",
    "",
  );
  const testDestId = endpoints.some(
    (ep) => ep.id === savedTestDestId && ep.status !== "Paused",
  )
    ? savedTestDestId
    : endpoints.find((ep) => ep.status !== "Paused")?.id || "";
  const [testSource, setTestSource, clearTestSource] = useScopedValue(
    scope,
    "project-studio-source",
    "Stripe",
  );
  const [testEventType, setTestEventType, clearTestEventType] = useScopedValue(
    scope,
    "project-studio-event-type",
    "payment_intent.succeeded",
  );
  const [testSimulateStatus, setTestSimulateStatus, clearTestStatus] =
    useScopedValue(scope, "project-studio-status", "200");
  const [testPayloadJson, setTestPayloadJson, clearTestPayload] =
    useScopedValue(
      scope,
      "project-studio-payload",
      live
        ? "{}"
        : JSON.stringify(
            {
              id: "pi_3Q9xM9eZvKYlo2C1",
              object: "payment_intent",
              amount: 4900,
              currency: "usd",
              customer: "cus_R92mK01x",
              metadata: { order_id: "ord_992817" },
            },
            null,
            2,
          ),
    );

  // Interactive Transformation Studio State
  const [transformInputJson, setTransformInputJson, clearTransformInput] =
    useScopedValue(
      scope,
      "project-transform-input",
      live
        ? "{}"
        : JSON.stringify(
            {
              event: "invoice.paid",
              data: {
                customer: "cus_R92mK01x",
                amount_paid: 1699,
                currency: "usd",
                status: "paid",
              },
            },
            null,
            2,
          ),
    );
  const [
    transformEnvelopeMode,
    setTransformEnvelopeMode,
    clearTransformEnvelope,
  ] = useScopedValue(scope, "project-transform-envelope", "envelope");
  const [transformTopicRename, setTransformTopicRename, clearTransformTopic] =
    useScopedValue(
      scope,
      "project-transform-topic",
      live ? "" : "billing.invoice.settled",
    );

  // Interactive Customer Portal Simulator State
  const [
    portalSubscribedEvents,
    setPortalSubscribedEvents,
    clearPortalSubscriptions,
  ] = useScopedValue(
    scope,
    "project-portal-subscriptions",
    live
      ? {}
      : {
          "payment.completed": true,
          "payment.failed": true,
          "refund.processed": true,
          "order.created": false,
          "subscription.cancelled": false,
        },
  );
  const [portalMerchantUrl, setPortalMerchantUrl, clearPortalUrl] =
    useScopedValue(
      scope,
      "project-portal-url",
      live ? "" : "https://merchant-app.example.com/webhooks",
    );
  const [portalTestReceipt, setPortalTestReceipt, clearPortalTestReceipt] =
    useScopedValue(scope, "project-portal-test-receipt", null);

  // Destination Creation (with Optional Auto-Replay defaults) & Secret Reveal
  const [revealedSecrets, setRevealedSecrets] = useState({});
  const [copiedId, setCopiedId] = useState(null);
  const [showAddDestModal, setShowAddDestModal] = useState(false);
  const [supportPrompt, setSupportPrompt] = useState("");
  const [supportReply, setSupportReply] = useState(
    "Ask any question about delivery retries, auto-replay policies, HMAC verification, or paste an Event ID for troubleshooting.",
  );
  /* eslint-disable react-hooks/set-state-in-effect */
  useEffect(() => {
    if (live && sectionId !== "destinations") {
      setLiveSecrets({});
      setRevealedSecrets({});
    }
  }, [live, sectionId]);
  // The selected project is external to these local draft controls; reset them when it changes.
  useEffect(() => {
    setSelectedDelivery(null);
    setRevealedSecrets({});
    setLiveSecrets({});
    setLiveEventDetail(null);
    setSourcePage(1);
    setSourceProviderFilter("All");
    setLogDestinationFilter("All");
    setLogRange({from:"",to:"",preset:"all"});
    setCopiedId(null);
    setLogQuery("");
    setLogStatusFilter("All");
    setLogHttpClassFilter("All");
    setLogSourceFilter("All");
    setSourceQuery("");
    setSourceStatusFilter("All");
    setShowAddSourceModal(false);
    setShowAddDestModal(false);
    setResourceEdit(null);
    setResourceDelete(null);
    setSupportPrompt("");
    setSupportReply(
      "Ask any question about delivery retries, auto-replay policies, HMAC verification, or paste an Event ID for troubleshooting.",
    );
  }, [scope]);
  useEffect(() => {
    if (!live || !activeProjectId || liveInventory.status !== "ready") return;
    const url = new URL(window.location.href);
    if (url.searchParams.get("alert_project") !== activeProjectId) return;
    const event = url.searchParams.get("alert_event");
    const target = url.searchParams.get("alert_destination");
    const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
    if (activeNav === "logs" && event && uuid.test(event)) {
      if (!detailScope) return;
      setLogQuery(event);
      setSelectedDelivery({scope:detailScope,id:event});
    }
    if (activeNav === "destinations" && target && uuid.test(target)) {
      const card = document.getElementById("destination-"+target);
      if (!card) return;
      card.scrollIntoView({block:"center"});
      card.focus({preventScroll:true});
    }
    for (const key of ["alert_project","alert_destination","alert_event"]) url.searchParams.delete(key);
    window.history.replaceState(window.history.state,"",url);
  }, [live, liveInventory.status, activeProjectId, detailScope, activeNav, endpoints]);
  /* eslint-enable react-hooks/set-state-in-effect */
  const [newDestName, setNewDestName] = useState("");
  const [newDestUrl, setNewDestUrl] = useState("");
  const [newDestAutoReplayEnabled, setNewDestAutoReplayEnabled] =
    useState(!live);
  const [newDestAutoReplayMode, setNewDestAutoReplayMode] =
    useState("on-recovery");
  const [newDestAutoReplayMaxAttempts, setNewDestAutoReplayMaxAttempts] =
    useState(5);

  // Team, Security, Billing & Flex Credits State
  const [teamMembers, setTeamMembers] = usePersistentState(
    activeEnvironment,
    "team",
    previewSandbox ? INITIAL_TEAM : [],
  );
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("Developer");
  const [memberToRemove, setMemberToRemove] = useState(null);
  const [apiKeys, setApiKeys, clearApiKeys, keyRecords] = useScopedList(
    scope,
    "api-keys",
    previewSandbox
      ? {
          [INITIAL_SCOPE]: [
            {
              id: "key_01",
              name: "Primary Backend Worker",
              prefix: "hs_test_9a4f1c...",
              last4: "8e2b",
              scopes: ["webhooks:write", "webhooks:read", "replay:execute"],
              createdAt: "2026-11-02",
              expiresAt: "2027-05-02",
              status: "active",
            },
          ],
        }
      : {},
  );
  const projectInventory = useMemo(
    () =>
      live
        ? projects
        : projects.map((p) => {
            const key = activeEnvironment + ":" + p.id;
            return {
              ...p,
              destinationsCount: (destinationRecords[key] || []).length,
              sourcesCount: (sourceRecords[key] || []).length,
              activeKeysCount: (keyRecords[key] || []).filter(
                (k) =>
                  k.status === "active" &&
                  (!k.expiresAt ||
                    k.expiresAt >= new Date().toISOString().slice(0, 10)),
              ).length,
            };
          }),
    [
      live,
      projects,
      activeEnvironment,
      destinationRecords,
      sourceRecords,
      keyRecords,
    ],
  );
  const [mfaEnabled, setMfaEnabled] = usePersistentState(
    activeEnvironment,
    "mfa",
    true,
  );
  const [ssrfProtection, setSsrfProtection] = usePersistentState(
    activeEnvironment,
    "ssrf",
    true,
  );
  const [payloadRedaction, setPayloadRedaction] = usePersistentState(
    activeEnvironment,
    "redaction",
    true,
  );
  const { planId: previewPlanId, setPlanId: setCurrentPlanId,
    flexBalance: previewFlexBalance, setFlexBalance: setFlexPurchasedBalance,
    records: billingRecords, setRecords: setBillingRecords } = previewBilling;
  const [flexCreditsChoice, setFlexCreditsChoice] = useState(25_000);
  // Toast Feedback Banner
  const [toast, setToast] = useState(null);


  return {
    liveInventory,
    liveAccount,
    projectSaving,
    setProjectSaving,
    mobileNavOpen,
    setMobileNavOpen,
    probingRoute,
    setProbingRoute,
    storageError,
    isSandboxEnv,
    setUserAccount,
    userAccount,
    profileNameInput,
    setProfileNameInput,
    newEmailInput,
    setNewEmailInput,
    emailVerifyCode,
    setEmailVerifyCode,
    previewEmailChallenge,
    setPreviewEmailChallenge,
    showDeleteAccountModal,
    setShowDeleteAccountModal,
    deleteAccountConfirmText,
    setDeleteAccountConfirmText,
    setAccountDeletedScreen,
    accountDeletedScreen,
    workspace,
    setWorkspace,
    workspaceNameInput,
    setWorkspaceNameInput,
    setProjects,
    projects,
    previewAccountUsage,
    setAccountUsage,
    setActiveProjectId,
    activeProjectId,
    showCreateProjectModal,
    setShowCreateProjectModal,
    newProjectName,
    setNewProjectName,
    projectToDelete,
    setProjectToDelete,
    deleteConfirmSlug,
    setDeleteConfirmSlug,
    scope,
    liveResources,
    deadLetterQueue,
    setSources,
    clearSources,
    setEndpoints,
    clearEndpoints,
    setConnections,
    clearConnections,
    connections,
    setLiveSecrets,
    activeScopeRef,
    endpoints,
    sources,
    issues,
    setIssues,
    clearIssues,
    alertChannels,
    setAlertChannels,
    clearAlertChannels,
    supportTickets,
    setSupportTickets,
    setEvents,
    clearEvents,
    events,
    selectedEventId,
    followReplay: (source, id) => setSelectedDelivery(prev =>
      prev?.scope === detailScope && prev.id === source ? {scope:detailScope,id} : prev),
    setSelectedEventId,
    liveEventDetail,
    sourceQuery,
    setSourceQuery,
    sourceProviderFilter,
    setSourceProviderFilter,
    sourceStatusFilter,
    setSourceStatusFilter,
    sourceSortBy,
    setSourceSortBy,
    sourceViewMode,
    setSourceViewMode,
    sourcePage,
    setSourcePage,
    showAddSourceModal,
    setShowAddSourceModal,
    resourceEdit,
    setResourceEdit,
    resourceDelete,
    setResourceDelete,
    newSourceName,
    setNewSourceName,
    newSourceProvider,
    setNewSourceProvider,
    SOURCES_PER_PAGE,
    liveSearchState,
    setLogPage,
    setLogPageSize,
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
    logRange, setLogRange,
    logDestinationFilter,
    setLogDestinationFilter,
    timeWindow,
    setTimeWindow,
    liveStreamActive,
    setLiveStreamActive,
    deliveryStreamStatus,
    clearStreamActive,
    setTestDestId,
    clearTestDestination,
    testDestId,
    testSource,
    setTestSource,
    clearTestSource,
    testEventType,
    setTestEventType,
    clearTestEventType,
    testSimulateStatus,
    setTestSimulateStatus,
    clearTestStatus,
    testPayloadJson,
    setTestPayloadJson,
    clearTestPayload,
    transformInputJson,
    setTransformInputJson,
    clearTransformInput,
    transformEnvelopeMode,
    setTransformEnvelopeMode,
    clearTransformEnvelope,
    transformTopicRename,
    setTransformTopicRename,
    clearTransformTopic,
    portalSubscribedEvents,
    setPortalSubscribedEvents,
    clearPortalSubscriptions,
    portalMerchantUrl,
    setPortalMerchantUrl,
    clearPortalUrl,
    portalTestReceipt,
    setPortalTestReceipt,
    clearPortalTestReceipt,
    revealedSecrets,
    setRevealedSecrets,
    copiedId,
    setCopiedId,
    showAddDestModal,
    setShowAddDestModal,
    newDestName,
    setNewDestName,
    newDestUrl,
    setNewDestUrl,
    newDestAutoReplayEnabled,
    setNewDestAutoReplayEnabled,
    newDestAutoReplayMode,
    setNewDestAutoReplayMode,
    newDestAutoReplayMaxAttempts,
    setNewDestAutoReplayMaxAttempts,
    teamMembers,
    setTeamMembers,
    inviteEmail,
    setInviteEmail,
    inviteRole,
    setInviteRole,
    memberToRemove,
    setMemberToRemove,
    apiKeys,
    setApiKeys,
    clearApiKeys,
    projectInventory,
    mfaEnabled,
    setMfaEnabled,
    ssrfProtection,
    setSsrfProtection,
    payloadRedaction,
    setPayloadRedaction,
    previewPlanId,
    setCurrentPlanId,
    flexCreditsChoice,
    setFlexCreditsChoice,
    previewFlexBalance,
    setFlexPurchasedBalance,
    billingRecords,
    setBillingRecords,
    supportPrompt,
    setSupportPrompt,
    supportReply,
    setSupportReply,
    toast,
    setToast,
  };
}
