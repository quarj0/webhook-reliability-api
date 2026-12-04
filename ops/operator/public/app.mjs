const byId = id => document.getElementById(id);
const message = byId("message");
const report = byId("report");
const periods = [...document.querySelectorAll("[data-days]")];
const number = new Intl.NumberFormat("en-GH");
const cedis = new Intl.NumberFormat("en-GH", { style: "currency", currency: "GHS", currencyDisplay: "code" });
const dateFormat = new Intl.DateTimeFormat("en-GH", { day: "numeric", month: "short", timeZone: "UTC" });
const timeFormat = new Intl.DateTimeFormat("en-GH", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" });

let activeDays = "7";
let snapshot;
let request;
let requestedDays;
let healthRequest;
let healthSnapshot;
let accessDenied = false;
let healthTimer;
const healthMessage = byId("health-message");
const healthReport = byId("health-report");

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function renderRows(id, entries) {
  byId(id).replaceChildren(...entries.map(([label, value]) => {
    const row = element("div");
    row.append(element("dt", label), element("dd", value));
    return row;
  }));
}

function renderTrend(daily) {
  const max = Math.max(1, ...daily.map(row => row.accepted));
  const rows = daily.map(row => {
    const date = dateFormat.format(new Date(row.date + "T00:00:00Z"));
    const line = element("div", undefined, "trend-row");
    const bars = element("div", undefined, "bars");
    for (const [kind, label] of [["accepted", "accepted"], ["delivered", "delivered"], ["failed", "failed"]]) {
      const bar = element("progress", undefined, kind);
      bar.value = row[kind];
      bar.max = max;
      bar.setAttribute("aria-label", `${date}, ${number.format(row[kind])} ${label}`);
      bars.append(bar);
    }
    const counts = element("span", [row.accepted, row.delivered, row.failed].map(value => number.format(value)).join(" / "), "trend-count");
    counts.setAttribute("aria-label", "Accepted / delivered / failed: " + counts.textContent);
    line.append(element("span", date), bars, counts);
    return line;
  });
  const earlier = rows.length > 7 ? element("details") : null;
  if (earlier) earlier.append(element("summary", "Show earlier days"), ...rows.splice(0, rows.length - 7));
  byId("trend").replaceChildren(...(earlier ? [earlier, ...rows] : rows));
}

function render(data) {
  const n = value => number.format(value);
  const { delivery, growth, billing, support } = data;
  const { queue } = delivery;
  const wait = queue.oldest_due_seconds;
  const oldest = wait == null ? "No Django deliveries ready" : wait < 60 ? `${n(wait)} s` :
    `${n(Math.floor(wait / 60))} min`;
  const rate = delivery.success_rate == null ? "No completed Django events" : delivery.success_rate + "%";
  const items = [];
  if (wait >= 120) items.push("Oldest ready Django delivery has been waiting " + oldest + ".");
  if (queue.expired) items.push(n(queue.expired) + " in-progress Django deliveries have expired leases.");
  if (support.urgent) items.push(n(support.urgent) + " urgent support tickets are active.");
  if (billing.refunds_for_review) items.push(n(billing.refunds_for_review) + " refunds flagged for review.");
  byId("attention-count").textContent = items.length ? items.length + " to review" : "Clear";
  byId("attention-heading").closest("section").toggleAttribute("data-attention", items.length > 0);
  byId("attention-list").replaceChildren(...(items.length ? items : ["No issues flagged by these checks. Go delivery is not included."]).map(item => element("li", item)));

  renderRows("health-kpis", [
    ["Expired leases", n(queue.expired)],
    ["Ready deliveries", n(queue.due)],
    ["Scheduled retries", n(queue.scheduled)],
    ["Active deliveries", n(queue.delivering)],
  ]);
  renderRows("queue-kpis", [
    ["Oldest ready delivery", oldest],
    ["Expired delivery leases", n(queue.expired)],
  ]);
  renderRows("delivery-kpis", [
    ["Accepted Django events", n(delivery.accepted)], ["Delivered", n(delivery.delivered)],
    ["Permanent failures", n(delivery.failed)], ["Recovered after retry", n(delivery.recovered)],
    ["Success rate", rate], ["Waiting", n(delivery.waiting)],
  ]);
  byId("delivery-note").textContent =
    `${rate}${delivery.success_rate == null ? "" : " of completed events delivered"} · ${n(delivery.waiting)} waiting in this period. Delivery counts use retained event history (up to ${n(data.retention_days)} days for completed events).`;
  renderTrend(delivery.daily);

  const capacity = data.customer_capacity;
  renderRows("capacity-kpis", capacity ? [
    ["Enabled workspaces", n(capacity.enabled_workspaces)],
    ["Enabled projects", n(capacity.active_projects)],
    ["Free plan projects", n(capacity.free)],
    ["Flex plan projects", n(capacity.flex)],
    ["Team plan projects", n(capacity.team)],
    ["Other or no active subscription", n(capacity.other_or_unassigned)],
  ] : [["Capacity metrics", "Not reported"]]);
  renderRows("growth-kpis", [
    ["New user signups", n(growth.signups)], ["New workspaces", n(growth.new_workspaces)],
    ["Workspaces sending Django events", n(growth.active_workspaces)],
    ["New workspaces with a successful Django delivery", `${n(growth.activated_workspaces)} of ${n(growth.new_workspaces)}`],
  ]);
  renderRows("billing-kpis", [
    ["Confirmed charges", cedis.format(billing.charges_minor / 100)],
    ["Processed refunds", cedis.format(billing.refunds_minor / 100)],
    ["Active Team passes expiring within 7 days", n(billing.team_expiring)],
    ["Flex credits remaining on active projects", n(billing.flex_remaining)],
  ]);
  renderRows("operations-kpis", [
    ["Open and in-progress tickets", n(support.open)],
    ["Urgent tickets", n(support.urgent)],
    ["Refunds requiring review", n(billing.refunds_for_review)],

  ]);
  const start = dateFormat.format(new Date(data.start));
  const end = dateFormat.format(new Date(data.as_of));
  const period = start === end ? start : `${start} to ${end}`;
  byId("period-description").textContent =
    `${period} UTC · ${n(data.test_workspaces_excluded)} test workspaces excluded from growth, delivery trends and billing.`;
}

async function refresh(days) {
  if (accessDenied) return;
  request?.abort();
  const current = new AbortController();
  request = current;
  requestedDays = days;
  byId("refresh").disabled = true;
  byId("export").disabled = true;
  message.removeAttribute("data-error");
  report.setAttribute("aria-busy", "true");
  message.textContent = snapshot ? "Refreshing report; showing the last successful snapshot…" : "Loading report…";
  try {
    const response = await fetch("/api/overview?include_operations=0&days=" + days, { cache: "no-store", redirect: "manual", signal: current.signal });
    if (response.status === 403 || response.status === 401 || response.redirected || response.type === "opaqueredirect") throw new Error("access");
    if (!response.ok) throw new Error("report");
    const data = await response.json();
    if (current.signal.aborted || accessDenied) return;
    render(data);
    activeDays = days;
    snapshot = data;
    for (const button of periods) button.setAttribute("aria-pressed", String(button.dataset.days === days));
    report.hidden = false;
    byId("export").disabled = false;
    message.textContent = "Updated " + timeFormat.format(new Date(data.as_of)) + " UTC";
  } catch (error) {
    if (current.signal.aborted) return;
    message.setAttribute("data-error", "");
    if (error.message === "access") {
      clearAccess();
    } else if (snapshot) {
      message.textContent = "Refresh failed. Showing stale data from " + timeFormat.format(new Date(snapshot.as_of)) + " UTC. Refresh to retry.";
      byId("export").disabled = false;
    } else {
      report.hidden = true;
      message.textContent = "The report is temporarily unavailable. Refresh to try again or open Service status.";
    }
  } finally {
    if (!current.signal.aborted && !accessDenied) {
      byId("refresh").disabled = false;
      report.removeAttribute("aria-busy");
    }
  }
}

function clearAccess() {
  accessDenied = true;
  request?.abort();
  healthRequest?.abort();
  clearTimeout(healthTimer);
  snapshot = undefined;
  healthSnapshot = undefined;
  report.hidden = true;
  healthReport.hidden = true;
  for (const id of ["attention-list", "health-kpis", "queue-kpis", "delivery-kpis", "delivery-note", "trend", "growth-kpis", "capacity-kpis", "billing-kpis", "operations-kpis", "service-kpis", "backup-kpis", "attention-count", "period-description"]) {
    byId(id).replaceChildren();
  }
  for (const button of [...periods, byId("refresh"), byId("export"), byId("health-refresh"), byId("auto-health")]) button.disabled = true;
  report.removeAttribute("aria-busy");
  healthReport.removeAttribute("aria-busy");
  message.setAttribute("data-error", "");
  byId("overview-access-retry").hidden = false;
  message.textContent = "Operator access could not be verified. Check your sign-in to continue with your authorized operator account.";
  healthMessage.textContent = "Operator access required.";
}

function renderHealth(data) {
  const { service, backup } = data;
  const serviceStates = { operational: "Operational", degraded: "Degraded", unavailable: "Unavailable" };
  const check = value => value === true ? "Passing" : value === false ? "Failed" : "Unavailable";
  const backupStates = { verified: "Verified", overdue: "Overdue", unknown: "Awaiting verification", unavailable: "Unavailable" };
  renderRows("service-kpis", [
    ["API & delivery", serviceStates[service.state] ?? "Unavailable"],
    ["Database", check(service.checks.database)],
    ["Cache", check(service.checks.cache)],
    ["Delivery pipeline", check(service.checks.delivery_pipeline)],
  ]);
  const healthValues = byId("service-kpis").querySelectorAll("dd");
  for (const value of healthValues) value.dataset.state = ["Passing", "Operational"].includes(value.textContent) ? "good" : "warning";
  renderRows("backup-kpis", [
    ["Archive status", backupStates[backup.state] ?? "Unavailable"],
    ["Last verified", backup.verified_at ? timeFormat.format(new Date(backup.verified_at)) + " UTC" : "Not reported"],
    ["Restore verification", "Not reported"],
  ]);
  byId("backup-kpis").querySelector("dd").dataset.state = backup.state === "verified" ? "good" : "warning";
}

function scheduleHealth() {
  clearTimeout(healthTimer);
  if (!accessDenied && !document.hidden && byId("auto-health").checked) {
    healthTimer = setTimeout(() => refreshHealth(), 60000);
  }
}

async function refreshHealth() {
  if (accessDenied || healthRequest) return;
  clearTimeout(healthTimer);
  const current = new AbortController();
  healthRequest = current;
  byId("health-refresh").disabled = true;
  healthReport.setAttribute("aria-busy", "true");
  healthMessage.removeAttribute("data-error");
  healthMessage.textContent = healthSnapshot ? "Refreshing health; showing previous checks…" : "Checking service health…";
  try {
    const response = await fetch("/api/health", { cache: "no-store", redirect: "manual", signal: current.signal });
    if (response.status === 401 || response.status === 403 || response.redirected || response.type === "opaqueredirect") {
      clearAccess();
      return;
    }
    if (!response.ok) throw new Error("health");
    const data = await response.json();
    if (current.signal.aborted || accessDenied) return;
    renderHealth(data);
    healthSnapshot = data;
    healthReport.hidden = false;
    healthMessage.textContent = "Checked " + timeFormat.format(new Date(data.as_of)) + " UTC";
  } catch {
    if (current.signal.aborted || accessDenied) return;
    healthMessage.setAttribute("data-error", "");
    healthMessage.textContent = healthSnapshot ?
      "Health check failed. Showing stale checks from " + timeFormat.format(new Date(healthSnapshot.as_of)) + " UTC." :
      "Health checks unavailable. Try again or open Service status.";
  } finally {
    healthRequest = undefined;
    if (!accessDenied) {
      byId("health-refresh").disabled = false;
      healthReport.removeAttribute("aria-busy");
      scheduleHealth();
    }
  }
}

function download() {
  if (!snapshot) return;
  const rows = [
    ["date_utc", "accepted", "delivered", "permanently_failed", "recovered_after_retry", "runtime_scope"],
    ...snapshot.delivery.daily.map(row => [row.date, row.accepted, row.delivered, row.failed, row.recovered, "django_only"]),
  ];
  const csv = rows.map(row => row.join(",")).join("\r\n") + "\r\n";
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = element("a");
  link.href = url;
  link.download = `hookstride-django-delivery-${snapshot.days}d-${snapshot.as_of.slice(0, 10)}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

for (const button of periods) button.addEventListener("click", () => {
  if (report.getAttribute("aria-busy") === "true" && button.dataset.days === requestedDays) return;
  if (snapshot && button.dataset.days === activeDays && report.getAttribute("aria-busy") !== "true" && !message.hasAttribute("data-error")) return;
  refresh(button.dataset.days);
});
byId("refresh").addEventListener("click", () => refresh(activeDays));
byId("export").addEventListener("click", download);
byId("health-refresh").addEventListener("click", refreshHealth);
byId("auto-health").addEventListener("change", scheduleHealth);
document.addEventListener("visibilitychange", scheduleHealth);
refresh(activeDays);
refreshHealth();
