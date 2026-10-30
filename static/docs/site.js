/* Webhook Reliability public developer docs. No third-party runtime. */
(function () {
  "use strict";

  const $ = (selector, root) => (root || document).querySelector(selector);
  const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));
  const escapeHtml = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[ch]);
  const pretty = (value) => JSON.stringify(value, null, 2);
  const baseUrl = location.protocol === "https:" ? location.origin : "https://<your-api-host>";
  const guides = [
    ["overview", "Introduction", "Get started", "overview webhooks delivery reliability"],
    ["quickstart", "Quickstart", "Get started", "account register token project API key first event"],
    ["authentication", "Authentication", "Get started", "bearer project key control token"],
    ["outbound", "Send outbound events", "Build with webhooks", "publish endpoint payload"],
    ["inbound", "Receive inbound events", "Build with webhooks", "source provider ingest verified"],
    ["routing", "Routing & fan-out", "Build with webhooks", "event filter rules multiple"],
    ["references", "Reference bindings", "Build with webhooks", "paystack shared reference payments"],
    ["signatures", "Signatures & providers", "Build with webhooks", "custom github paystack stripe hmac"],
    ["lifecycle", "Delivery lifecycle", "Delivery & operations", "retries statuses worker"],
    ["replay", "Idempotency & replay", "Delivery & operations", "replay redispatch deduplication"],
    ["errors", "Errors & limits", "Delivery & operations", "429 401 409 413 quota"],
    ["reference", "API reference", "Reference", "operations endpoints OpenAPI"]
  ];
  const samples = {
    overview: {title: "Inspect API health", method: "GET", path: "/health/", output: {status:"ok"}, status:"200 OK"},
    quickstart: {title: "Register your account", method: "POST", path: "/control/v1/auth/register/", body: {email:"you@example.com",password:"<strong-password>",account_name:"Example Company",project_name:"Production"}, output:{token:"whrctl_<your-control-token>",expires_at:"2026-11-01T12:00:00Z",user:{id:"<user-id>",email:"you@example.com"}},status:"201 Created"},
    authentication: {title: "Get your control profile", method:"GET", path:"/control/v1/me/",auth:"control",output:{user:{id:"<user-id>",email:"you@example.com"},memberships:[{account_name:"Example Company",role:"owner"}]},status:"200 OK"},
    outbound: {title: "Queue a webhook delivery", method:"POST",path:"/api/v1/events/",auth:"project",idempotency:true,body:{endpoint:"<destination-uuid>",event_type:"order.confirmed",payload:{order_id:"order_849",status:"confirmed"}},output:{id:"<event-uuid>",status:"pending"},status:"201 Created"},
    inbound: {title:"Register an inbound source",method:"POST",path:"/api/v1/sources/",auth:"project",body:{name:"Orders service",provider:"custom",routing:"rules"},output:{id:"<source-uuid>",ingest_url:"https://<your-api-host>/ingest/v1/<source-uuid>/",signing_secret:"<shown-once>"},status:"201 Created"},
    routing: {title:"Add an event route",method:"POST",path:"/api/v1/routes/",auth:"project",body:{source:"<source-uuid>",endpoint:"<destination-uuid>",event_pattern:"order.*",match_path:"data.status",match_value:"confirmed"},output:{id:"<route-uuid>",event_pattern:"order.*"},status:"201 Created"},
    references: {title:"Bind a trusted reference",method:"POST",path:"/api/v1/reference-bindings/",auth:"project",body:{source:"<shared-source-uuid>",endpoint:"<destination-uuid>",reference:"ORDER-849"},output:{id:"<binding-uuid>",reference:"ORDER-849"},status:"201 Created"},
    signatures: {title:"List configured sources",method:"GET",path:"/api/v1/sources/",auth:"project",output:{count:1,results:[{name:"Orders service",provider:"custom"}]},status:"200 OK"},
    lifecycle: {title:"Inspect a delivery",method:"GET",path:"/api/v1/events/<event-uuid>/",auth:"project",output:{id:"<event-uuid>",status:"delivered",attempt_count:1,attempts:[{status_code:200}]},status:"200 OK"},
    replay: {title:"Replay a terminal event",method:"POST",path:"/api/v1/events/<event-uuid>/replay/",auth:"project",output:{id:"<replayed-event-uuid>",replayed_from:"<event-uuid>"},status:"201 Created"},
    errors: {title:"Inspect monthly usage",method:"GET",path:"/api/v1/usage/",auth:"project",output:{events_ingested:25,event_quota:1000,events_remaining:975},status:"200 OK"},
    reference: {title:"Load the OpenAPI contract",method:"GET",path:"/schema/?format=json",output:{openapi:"3.0.3",paths:{"...":{}}},status:"200 OK"}
  };
  const state = {language:"curl", current:"overview", example:samples.overview, schema:null, operations:[], endpointMap:new Map(), searchResults:[], searchIndex:0};
  const httpMethods = ["get","post","put","patch","delete"];

  function methodClass(method) {
    const value = String(method || "").toLowerCase();
    return httpMethods.includes(value) ? value : "get";
  }
  function endpointId(method,path) {
    return "endpoint-" + String(method + "-" + path).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  }
  function routeGroup(path, op) {
    if (path.startsWith("/ingest/")) return "Incoming receiver";
    if (path.startsWith("/control/")) return "Control plane";
    if (path.startsWith("/rapidapi/")) return "RapidAPI";
    if (path.includes("/sources/") || path.includes("/routes/") || path.includes("/reference-bindings/")) return "Inbound routing";
    if (path.includes("/inbound-events/") || path.includes("/ingress-stats/")) return "Inbound history";
    if (path.includes("/events/") || path.includes("/endpoints/")) return "Outbound delivery";
    if (path.includes("/usage/") || path.includes("/stats/")) return "Analytics";
    if (path.startsWith("/health") || path.startsWith("/ready") || path.startsWith("/status")) return "Operations";
    return (op.tags && op.tags[0]) || "Other";
  }
  function needsAuth(op, path) {
    const security = op.security === undefined ? (state.schema && state.schema.security || []) : op.security;
    return Array.isArray(security) && security.length > 0 ? (path.startsWith("/control/") ? "control" : "project") : null;
  }
  function resolveSchema(schema, depth, seen) {
    const level = depth || 0;
    if (!schema || level > 5) return schema || {};
    const refs = seen || [];
    if (schema.$ref) {
      if (refs.includes(schema.$ref) || !schema.$ref.startsWith("#/")) return {type:"object"};
      const path = schema.$ref.slice(2).split("/").map((p) => p.replace(/~1/g,"/").replace(/~0/g,"~"));
      let nested = state.schema;
      path.forEach((p) => { nested = nested && nested[p]; });
      return resolveSchema(nested, level + 1, refs.concat(schema.$ref));
    }
    if (Array.isArray(schema.allOf)) {
      const parts = schema.allOf.map((part) => resolveSchema(part, level + 1, refs));
      return {...schema,type:"object",properties:Object.assign({},...parts.map((part)=>part.properties||{})),required:[...new Set(parts.flatMap((part)=>part.required||[]))]};
    }
    return schema;
  }
  function sampleValue(schema, depth) {
    const s = resolveSchema(schema); const d = depth || 0;
    if (d > 3) return "<value>";
    if (s.example !== undefined) return s.example;
    if (s.default !== undefined) return s.default;
    if (Array.isArray(s.enum) && s.enum.length) return s.enum[0];
    if (s.format === "uuid") return "<uuid>";
    if (s.format === "email") return "you@example.com";
    if (s.format === "date-time") return "2026-11-01T00:00:00Z";
    if (s.type === "array") return [sampleValue(s.items || {},d+1)];
    if (s.type === "object" || s.properties) {
      const output = {};
      Object.entries(s.properties||{}).slice(0,10).forEach(([key,value]) => {
        if (!value.readOnly) output[key] = sampleValue(value,d+1);
      });
      return output;
    }
    if (s.type === "boolean") return true;
    if (s.type === "number" || s.type === "integer") return 1;
    return "<value>";
  }
  function requestSchema(op) {
    const content = op.requestBody && op.requestBody.content || {};
    const selected = content["application/json"] || Object.values(content)[0];
    return selected ? selected.schema : null;
  }
  function responseExample(op) {
    const responses = op.responses || {};
    const code = Object.keys(responses).find((key) => key.startsWith("2")) || "200";
    const response = responses[code] || {};
    const selected = response.content && (response.content["application/json"] || Object.values(response.content)[0]);
    return {code,output:selected && selected.schema ? sampleValue(selected.schema) : {status:"success"}};
  }

  function curlFor(sample) {
    const lines = ["curl --request " + sample.method + " '" + baseUrl + sample.path + "'"];
    if (sample.auth) lines.push("  --header 'Authorization: Bearer " + (sample.auth === "control" ? "whrctl_<control-token>" : "whrk_<project-key>") + "'");
    if (sample.idempotency) lines.push("  --header 'Idempotency-Key: event-849'");
    if (sample.body) {
      lines.push("  --header 'Content-Type: application/json'");
      lines.push("  --data '" + JSON.stringify(sample.body) + "'");
    }
    return lines.join(" \\\n");
  }
  function jsFor(sample) {
    const headers = {};
    if (sample.auth) headers.Authorization = "Bearer " + (sample.auth === "control" ? "whrctl_<control-token>" : "whrk_<project-key>");
    if (sample.idempotency) headers["Idempotency-Key"] = "event-849";
    if (sample.body) headers["Content-Type"] = "application/json";
    const lines = ["// Run from a trusted server. Do not expose API keys in browser bundles.",
      "const response = await fetch(" + JSON.stringify(baseUrl + sample.path) + ", {",
      "  method: " + JSON.stringify(sample.method) + ","];
    if (Object.keys(headers).length) lines.push("  headers: " + pretty(headers).replace(/\n/g,"\n  ") + ",");
    if (sample.body) lines.push("  body: JSON.stringify(" + pretty(sample.body).replace(/\n/g,"\n  ") + "),");
    lines.push("});", "const data = await response.json();", "console.log(response.status, data);");
    return lines.join("\n");
  }
  function pythonFor(sample) {
    const lines = ["import json", "import urllib.request", "", "url = " + JSON.stringify(baseUrl + sample.path)];
    const headers = {};
    if (sample.auth) headers.Authorization = "Bearer " + (sample.auth === "control" ? "whrctl_<control-token>" : "whrk_<project-key>");
    if (sample.idempotency) headers["Idempotency-Key"] = "event-849";
    if (sample.body) headers["Content-Type"] = "application/json";
    lines.push("headers = json.loads(" + JSON.stringify(JSON.stringify(headers)) + ")");
    if (sample.body) lines.push("payload = json.loads(" + JSON.stringify(JSON.stringify(sample.body)) + ")", "body = json.dumps(payload).encode('utf-8')");
    else lines.push("body = None");
    lines.push("request = urllib.request.Request(url, data=body, headers=headers, method=" + JSON.stringify(sample.method) + ")",
      "with urllib.request.urlopen(request, timeout=15) as res:",
      "    print(res.status, res.read().decode())");
    return lines.join("\n");
  }
  function renderExample() {
    const sample = state.example || samples.overview;
    $("#example-title").textContent = sample.title;
    $("#example-code").textContent = state.language === "python" ? pythonFor(sample) : state.language === "javascript" ? jsFor(sample) : curlFor(sample);
    $("#example-response").textContent = typeof sample.output === "string" ? sample.output : pretty(sample.output || {});
    $("#response-status").textContent = sample.status || "200 OK";
    $$("[data-language]").forEach((button) => button.setAttribute("aria-selected", String(button.dataset.language === state.language)));
  }
  function closeNav() {
    const nav = $("#docs-nav");
    nav.classList.remove("open");
    $("#nav-scrim").hidden = true;
    $("#menu-toggle").setAttribute("aria-expanded","false");
  }
  function showPage(route) {
    const op = state.endpointMap.get(route);
    let page = route;
    if (op) page = "endpoint-detail";
    if (!$("#page-" + page)) {
      route = "overview";
      page = "overview";
    }
    $$(".doc-page").forEach((node) => { node.hidden = node.dataset.page !== page; });
    $$("[data-route]").forEach((link) => link.classList.toggle("active", link.dataset.route === route));
    $$("[data-header-link]").forEach((link) => link.classList.toggle("is-current", link.dataset.headerLink === (page === "endpoint-detail" ? "reference" : route === "overview" ? "overview" : "reference")));
    state.current = route;
    if (op) { renderEndpoint(op); state.example = exampleForOperation(op); }
    else state.example = samples[route] || samples.overview;
    renderExample(); closeNav();
    window.scrollTo({top:0,behavior:"instant"});
    if (op) {
      const group = $$(".api-group").find((node) => node.contains($('[data-route="' + route + '"]',node)));
      if (group) group.open = true;
    }
  }
  function currentRoute() {
    const fragment = decodeURIComponent(location.hash.replace(/^#/,""));
    if (fragment && (samples[fragment] || state.endpointMap.has(fragment))) showPage(fragment);
    else showPage("overview");
  }
  function groupOps() {
    const groups = new Map();
    state.operations.forEach((operation) => {
      if (!groups.has(operation.group)) groups.set(operation.group, []);
      groups.get(operation.group).push(operation);
    });
    return groups;
  }
  function renderNav() {
    const nav = $("#api-nav");
    if (!state.operations.length) { nav.textContent = "OpenAPI reference unavailable"; return; }
    nav.innerHTML = Array.from(groupOps()).map(([group,items]) => {
      const links = items.map((op) => '<a class="nav-item" href="#' + escapeHtml(op.id) + '" data-route="' + escapeHtml(op.id) + '"><span class="http-method ' + methodClass(op.method) + '">' + escapeHtml(op.method) + '</span><span class="api-path-label">' + escapeHtml(op.path) + '</span></a>').join("");
      return '<details class="api-group"><summary>' + escapeHtml(group) + '<small>' + items.length + '</small></summary>' + links + '</details>';
    }).join("");
  }
  function renderReference() {
    const target = $("#reference-index");
    const count = $("#reference-count");
    count.textContent = state.operations.length + " API operations";
    if (!state.operations.length) {
      target.innerHTML = '<p class="reference-loading">The live schema is unavailable. Try the <a href="/schema/?format=json" target="_blank" rel="noopener noreferrer">raw OpenAPI contract</a> or <a href="/docs/swagger/" target="_blank" rel="noopener noreferrer">Swagger</a>.</p>';
      return;
    }
    target.innerHTML = Array.from(groupOps()).map(([group,items]) => {
      const rows = items.map((op) => {
        return '<a class="endpoint-row" href="#' + escapeHtml(op.id) + '"><b class="http-method ' + methodClass(op.method) + '">' + escapeHtml(op.method) + '</b><span class="endpoint-path">' + escapeHtml(op.path) + '</span><span class="endpoint-desc">' + escapeHtml(op.summary) + '</span><span class="endpoint-arrow">↗</span></a>';
      }).join("");
      return '<section class="reference-group"><h2>' + escapeHtml(group) + ' <small>' + items.length + ' operations</small></h2>' + rows + '</section>';
    }).join("");
  }
  function exampleForOperation(op) {
    const body = requestSchema(op.details);
    const response = responseExample(op.details);
    return {
      title: op.summary || op.method + " " + op.path,
      method: op.method,
      path: op.path.replace(/{([^}]+)}/g,"<$1>"),
      auth: needsAuth(op.details,op.path),
      idempotency: op.method === "POST" && op.path === "/api/v1/events/",
      body: body ? sampleValue(body) : undefined,
      output: response.output,
      status: response.code + (response.code.startsWith("2") ? " Success" : "")
    };
  }
  function fieldRows(schema, heading) {
    const fields = resolveSchema(schema);
    const entries = Object.entries(fields.properties || {});
    if (!entries.length) return '<p class="subtle">No structured ' + escapeHtml(heading) + ' fields are documented for this operation.</p>';
    const required = fields.required || [];
    const body = entries.map(([name,field]) => {
      const prop = resolveSchema(field);
      return '<tr><td><code>' + escapeHtml(name) + '</code>' + (required.includes(name) ? ' <span class="required">required</span>' : '') + '</td><td>' + escapeHtml(prop.type || prop.format || "value") + '</td><td>' + escapeHtml(String(prop.description || "").replace(/<[^>]*>/g," ").slice(0,200)) + '</td></tr>';
    }).join("");
    return '<table class="endpoint-table"><thead><tr><th>Field</th><th>Type</th><th>Description</th></tr></thead><tbody>' + body + '</tbody></table>';
  }
  function renderEndpoint(op) {
    const details = op.details;
    const target = $("#endpoint-details");
    const safeDescription = escapeHtml(String(details.description || "").replace(/<[^>]*>/g," ").slice(0,1400));
    const parameters = Array.isArray(details.parameters) ? details.parameters : [];
    const paramsHtml = parameters.length
      ? '<table class="endpoint-table"><thead><tr><th>Parameter</th><th>In</th><th>Required</th></tr></thead><tbody>' + parameters.map((p) => '<tr><td><code>' + escapeHtml(p.name) + '</code></td><td>' + escapeHtml(p.in) + '</td><td>' + (p.required ? "Yes":"No") + '</td></tr>').join("") + '</tbody></table>'
      : '<p class="subtle">No query or path parameters are specified.</p>';
    const bodySchema = requestSchema(details);
    const responses = Object.entries(details.responses || {}).map(([status,value]) => '<span class="tag">' + escapeHtml(status) + ' · ' + escapeHtml(value.description || "response") + '</span>').join(" ");
    target.innerHTML = '<div class="breadcrumbs">API REFERENCE <span>/</span> ' + escapeHtml(op.group) + '</div>' +
      '<a href="#reference" class="subtle">← All endpoints</a>' +
      '<h1>' + escapeHtml(op.summary || "API operation") + '<span class="heading-accent">.</span></h1>' +
      '<p class="lead">' + (safeDescription || "Read the contract, required fields, and response codes for this API operation.") + '</p>' +
      '<div class="endpoint-detail-badge"><b class="http-method ' + methodClass(op.method) + '">' + escapeHtml(op.method) + '</b>' + escapeHtml(op.path) + '</div>' +
      '<h2>Authentication</h2><p>' + (needsAuth(details,op.path) === "control" ? "Control-plane bearer token required." : needsAuth(details,op.path) ? "Project-scoped API bearer key required." : "No bearer key declared in this OpenAPI operation. Some public callbacks require provider signatures.") + '</p>' +
      '<h2>Path & query parameters</h2>' + paramsHtml +
      (bodySchema ? '<h2>JSON request body</h2>' + fieldRows(bodySchema,"request") : '<h2>Request body</h2><p>No JSON request body specified.</p>') +
      '<h2>Responses</h2><p>' + (responses || "See the OpenAPI schema for response details.") + '</p>' +
      '<a class="next-page" href="#reference"><span><small>BACK TO</small><strong>All API operations</strong><span>Browse the complete reference.</span></span><b>→</b></a>';
  }
  async function loadOpenAPI() {
    try {
      const response = await fetch("/schema/?format=json", {headers:{"Accept":"application/json"},credentials:"omit"});
      if (!response.ok) throw Error("OpenAPI unavailable");
      const json = await response.json();
      if (!json || !json.paths || typeof json.paths !== "object") throw Error("Invalid OpenAPI schema");
      state.schema = json;
      state.operations = [];
      Object.entries(json.paths).forEach(([path,methods]) => {
        httpMethods.forEach((method) => {
          const op = methods && methods[method];
          if (!op) return;
          state.operations.push({
            id:endpointId(method,path),
            group:routeGroup(path,op),
            method:method.toUpperCase(),
            path,
            summary:op.summary || op.operationId || path,
            details:op
          });
        });
      });
      state.operations.sort((a,b) => a.group.localeCompare(b.group) || a.path.localeCompare(b.path) || a.method.localeCompare(b.method));
      state.endpointMap = new Map(state.operations.map((op) => [op.id,op]));
    } catch (_error) {
      state.operations = [];
      state.endpointMap = new Map();
    }
    renderNav(); renderReference(); currentRoute();
    if (!$("#search-overlay").hidden) updateSearch();
  }
  function searchItems() {
    return guides.map(([id,label,section,keywords]) => ({id,label,section,keywords,type:"GUIDE"}))
      .concat(state.operations.map((op) => ({id:op.id,label:op.path,section:op.group,keywords:op.summary + " " + op.method,type:op.method})));
  }
  function updateSearch() {
    const input = $("#search-input");
    const query = input.value.trim().toLowerCase();
    const matches = searchItems().filter((item) => !query || (item.label + " " + item.section + " " + item.keywords).toLowerCase().includes(query)).slice(0,35);
    state.searchResults = matches;
    state.searchIndex = Math.min(state.searchIndex,matches.length-1);
    if (state.searchIndex < 0) state.searchIndex = 0;
    $("#search-results").innerHTML = matches.length
      ? matches.map((item,index) => '<a href="#' + escapeHtml(item.id) + '" class="search-result' + (index === state.searchIndex ? ' selected' : '') + '" data-search-index="' + index + '"><span class="search-result-type">' + escapeHtml(item.type) + '</span><strong>' + escapeHtml(item.label) + '</strong><small>' + escapeHtml(item.section) + '</small></a>').join("")
      : '<div class="search-empty">No matches. Try an endpoint path, keyword or event type.</div>';
  }
  let previousFocus = null;
  function openSearch() {
    previousFocus = document.activeElement;
    $("#search-overlay").hidden = false;
    state.searchIndex = 0;
    $("#search-input").value = "";
    updateSearch();
    $("#search-input").focus();
  }
  function closeSearch() {
    $("#search-overlay").hidden = true;
    if (previousFocus && previousFocus.focus) previousFocus.focus();
  }
  function navigateSearch() {
    const found = state.searchResults[state.searchIndex];
    if (!found) return;
    closeSearch();
    location.hash = found.id;
    currentRoute();
  }
  async function copyText(text, button) {
    let success = false;
    try {
      if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); success = true; }
      else {
        const area = document.createElement("textarea");
        area.value = text; area.style.position = "fixed"; area.style.opacity = "0";
        document.body.appendChild(area); area.select();
        success = document.execCommand("copy");
        area.remove();
      }
    } catch (_error) { success = false; }
    const before = button.textContent;
    button.textContent = success ? "Copied ✓" : "Select to copy";
    if (!success) {
      const node = button.id === "copy-example" ? $("#example-code") : document.getElementById(button.dataset.copyTarget);
      if (node) { const selection = window.getSelection(); const range = document.createRange(); range.selectNodeContents(node); selection.removeAllRanges(); selection.addRange(range); }
    }
    window.setTimeout(() => {button.textContent = before;},1800);
  }
  function setTheme(mode) {
    document.documentElement.dataset.theme = mode;
    $("#theme-toggle").setAttribute("aria-label",mode === "dark" ? "Switch to light mode" : "Switch to dark mode");
    $('meta[name="theme-color"]').setAttribute("content",mode === "dark" ? "#11121c" : "#f8f7f4");
    try { localStorage.setItem("wr-docs-theme",mode); } catch (_error) { /* storage disabled */ }
  }
  function bindInteractions() {
    $("#theme-toggle").addEventListener("click",() => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
    $("#menu-toggle").addEventListener("click",() => {
      const opened = $("#docs-nav").classList.toggle("open");
      $("#nav-scrim").hidden = !opened;
      $("#menu-toggle").setAttribute("aria-expanded",String(opened));
    });
    $("#nav-scrim").addEventListener("click",closeNav);
    $("#search-trigger").addEventListener("click",openSearch);
    $("#search-close").addEventListener("click",closeSearch);
    $("#search-backdrop").addEventListener("click",closeSearch);
    $("#search-input").addEventListener("input",()=> {state.searchIndex=0;updateSearch();});
    $("#search-results").addEventListener("click",(event) => {
      if (event.target.closest(".search-result")) closeSearch();
    });
    document.addEventListener("keydown",(event) => {
      const overlayOpen = !$("#search-overlay").hidden;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {event.preventDefault();overlayOpen?closeSearch():openSearch();return;}
      if (!overlayOpen) return;
      if (event.key === "Escape") {event.preventDefault();closeSearch();return;}
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const delta = event.key === "ArrowDown" ? 1:-1;
        state.searchIndex = (state.searchIndex + delta + state.searchResults.length) % (state.searchResults.length || 1);
        updateSearch();
        const active = $('[data-search-index="' + state.searchIndex + '"]');
        if (active) active.scrollIntoView({block:"nearest"});
      }
      if (event.key === "Enter") {event.preventDefault();navigateSearch();}
      if (event.key === "Tab") {
        const focusable = $$("#search-overlay input, #search-overlay button, #search-overlay a").filter((n) => n.offsetParent !== null);
        if (!focusable.length) return;
        const first = focusable[0],last = focusable[focusable.length-1];
        if (event.shiftKey && document.activeElement === first) {event.preventDefault();last.focus();}
        if (!event.shiftKey && document.activeElement === last) {event.preventDefault();first.focus();}
      }
    });
    $$("[data-language]").forEach((button) => button.addEventListener("click",() => {state.language=button.dataset.language;renderExample();}));
    $("#copy-example").addEventListener("click",(event) => copyText($("#example-code").textContent,event.currentTarget));
    $$("[data-copy-target]").forEach((button) => button.addEventListener("click",(event) => {
      const target = document.getElementById(button.dataset.copyTarget);
      if (target) copyText(target.textContent,event.currentTarget);
    }));
    window.addEventListener("hashchange",currentRoute);
  }
  function init() {
    bindInteractions();
    let saved;
    try { saved = localStorage.getItem("wr-docs-theme"); } catch (_error) { /* storage disabled */ }
    setTheme(saved === "dark" || saved === "light" ? saved : window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    renderExample(); currentRoute(); loadOpenAPI();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded",init);
  else init();
})();
