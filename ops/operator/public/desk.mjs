const $ = id => document.getElementById(id);
const el = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
};
const time = value => value ? new Date(value).toLocaleString("en-GB", {timeZone:"UTC"}) + " UTC" : "—";
const label = value => String(value ?? "—").replaceAll("_", " ");
const activeStatuses = ["open", "in_progress"];
const priorityOptions = ["normal", "high", "urgent"];
const list = $("desk-list"), detail = $("desk-detail"), message = $("desk-message");
let view = "tickets", page = 1, next = null, filters = new URLSearchParams();
let listController, detailController, saving = false, denied = false;
let activeDetail = null;
const presenceDisplayMs = 10_000;
let presenceEpoch = 0, presenceTimer, presenceLabel;

function clearTicketPresence() {
  presenceEpoch++;
  clearTimeout(presenceTimer);
  presenceTimer = undefined;
  if (presenceLabel) presenceLabel.textContent = "Unknown";
  presenceLabel = undefined;
}
function presenceSnapshot() {
  return {epoch:presenceEpoch, wall:Date.now(), monotonic:performance.now(),
    foreground:document.visibilityState === "visible"};
}
function showTicketPresence(cell, snapshot) {
  if (!snapshot || !snapshot.foreground || snapshot.epoch !== presenceEpoch || document.visibilityState !== "visible") return;
  // The API exposes no marker age. Keep a short display window and count
  // request latency and clock/sleep time against it.
  const remaining = presenceDisplayMs - Math.max(Date.now() - snapshot.wall, performance.now() - snapshot.monotonic);
  if (remaining <= 0) return;
  presenceLabel = cell;
  cell.textContent = "Customer recently opened this ticket";
  presenceTimer = setTimeout(() => {
    if (snapshot.epoch === presenceEpoch) clearTicketPresence();
  }, remaining);
}
document.addEventListener("visibilitychange", clearTicketPresence);
for (const event of ["blur", "focus", "pagehide", "pageshow"]) window.addEventListener(event, clearTicketPresence);

function notice(text, error = false) {
  message.textContent = text;
  message.toggleAttribute("data-error", error);
}
function clearAccess() {
  denied = true;
  clearTicketPresence();
  listController?.abort();
  detailController?.abort();
  activeDetail = null;
  list.replaceChildren();
  detail.replaceChildren();
  $("desk-content").hidden = true;
  for (const button of document.querySelectorAll("[data-view]")) button.disabled = true;
  $("desk-access-retry").hidden = false;
  notice("Staff access could not be verified. Check your sign-in to continue with your authorized operator account.", true);
}
async function api(path, options = {}) {
  if (denied) throw new Error("Access denied.");
  let response;
  try {
    response = await fetch("/api/" + path, {cache:"no-store", redirect:"manual", ...options});
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new Error("Unable to reach the support API. Check your connection or the service status, then retry.");
  }
  if (response.status === 401 || response.status === 403 || response.type === "opaqueredirect" || response.redirected) {
    clearAccess();
    throw new Error("Staff access required.");
  }
  if (!response.ok) {
    throw new Error(({400:"Invalid request. Check the filters or message; remove any credentials.",404:"Record unavailable.",409:"Ticket changed. Reload before saving.",429:"Too many requests. Try again later.",503:"Support API temporarily unavailable. Check service status and retry. Your sign-in may still be valid."})[response.status] ?? "Request failed. Try again.");
  }
  return response.json();
}
function action(text, fn) {
  const button = el("button", text, "secondary");
  button.type = "button";
  button.addEventListener("click", () => { if (!saving && !denied) fn(); });
  return button;
}
function pair(name, value, rendered) {
  const row = el("div"), cell = el("dd", value ?? "—");
  row.append(el("dt", name), cell);
  rendered?.(cell);
  return row;
}
function rows(parent, entries) {
  const dl = el("dl", undefined, "rows");
  dl.append(...entries.map(([name,value,rendered]) => pair(name,value,rendered)));
  parent.append(dl);
}
function heading(parent, title) { parent.append(el("h3", title, "desk-section-title")); }
function block(parent, title, body) {
  const article = el("article", undefined, "desk-note");
  article.append(el("strong", title), el("p", body || "—"));
  parent.append(article);
}
function empty(parent, text) { parent.append(el("p", text, "muted")); }
function entry(title, subtitle, fn) {
  const button = el("button", undefined, "desk-item");
  button.type = "button";
  button.append(el("strong", title), el("span", subtitle));
  button.addEventListener("click", () => { if (!saving && !denied) fn(); });
  return button;
}
function ticketEntry(t) {
  return entry(t.subject, t.reference + " · " + label(t.status) + " · " + label(t.priority) + " · " + label(t.category) + " · " + (t.assigned_to_me ? "Mine" : t.assigned_to ? "Assigned" : "Unassigned") + (t.recovery_state ? " · Recovery: " + label(t.recovery_state) : ""), () => inspect("tickets/" + t.id, renderTicket));
}
function renderAudit(item) {
  clearTicketPresence();
  detailController?.abort();
  activeDetail = null;
  detail.replaceChildren(el("h2", "Operator activity entry"));
  empty(detail, "Read-only audit metadata. Customer messages and sensitive records are not shown here.");
  rows(detail, [["Action", item.change_message], ["Occurred", time(item.action_time)], ["Staff ID", item.user_id], ["Record reference", item.object_id]]);
  if (window.matchMedia("(max-width: 850px)").matches) detail.scrollIntoView({block:"start"});
}
function resetDetail() {
  clearTicketPresence();
  detailController?.abort();
  activeDetail = null;
  detail.replaceChildren(el("p", view === "audit" ? "Select an activity entry to view its audit metadata." : "Select a record to inspect.", "muted"));
}
function setView(newView) {
  if (saving || denied) return;
  view = newView;
  page = 1; next = null; filters = new URLSearchParams();
  resetDetail();
  $("ticket-filter").hidden = view !== "tickets";
  $("customer-filter").hidden = view !== "customers";
  $("desk-title").textContent = {tickets:"Support tickets",customers:"Customers & workspaces",audit:"Operator activity","support-reports":"Support performance",announcements:"Customer announcements","commercial-settings":"Plans & commercial settings"}[view];
  for (const button of document.querySelectorAll("[data-view]")) button.setAttribute("aria-pressed", String(button.dataset.view === view));
  $("ticket-filter").reset(); $("customer-filter").reset();
  loadList();
}
async function loadList() {
  if (denied) return;
  listController?.abort();
  const current = new AbortController();
  listController = current;
  list.replaceChildren(el("p", "Loading…", "muted"));
  $("prev-page").disabled = $("next-page").disabled = true;
  notice("");
  try {
    const query = new URLSearchParams(filters);
    query.set("page", String(page));
    const data = await api(view === "commercial-settings" ? view : view + "?" + query, {signal:current.signal});
    if (current.signal.aborted || denied) return;
    list.replaceChildren();
    if (view === "support-reports") { renderReport(data); return; }
    if (view === "announcements") { renderAnnouncements(data); return; }
    if (view === "commercial-settings") { renderCommercial(data); return; }
    const items = view === "tickets" ? data.tickets : view === "customers" ? data.customers : data.entries;
    for (const item of items) {
      if (view === "tickets") list.append(ticketEntry(item));
      else if (view === "customers") list.append(entry(item.name, item.slug + " · " + (item.active ? "Enabled" : "Disabled"), () => inspect("customers/" + item.id, renderCustomer)));
      else list.append(entry(item.change_message, time(item.action_time) + " · Staff ID " + item.user_id, () => renderAudit(item)));
    }
    if (!items.length) empty(list, "No matching records.");
    next = data.next_page;
    $("page-number").textContent = "Page " + page;
    $("prev-page").disabled = page <= 1;
    $("next-page").disabled = !next;
  } catch (error) {
    if (current.signal.aborted || denied) return;
    next = null;
    list.replaceChildren(el("p", "Unable to load results.", "muted"), action("Retry", loadList));
    notice(error.message, true);
  }
}
async function inspect(path, render) {
  if (denied) return;
  clearTicketPresence();
  const snapshot = presenceSnapshot();
  detailController?.abort();
  const current = new AbortController();
  detailController = current;
  activeDetail = null;
  detail.replaceChildren(el("p", "Loading details…", "muted"));
  try {
    const data = await api(path, {signal:current.signal});
    if (current.signal.aborted || denied) return;
    activeDetail = path;
    detail.replaceChildren();
    render(data, snapshot);
    if (window.matchMedia("(max-width: 850px)").matches) detail.scrollIntoView({block:"start"});
  } catch (error) {
    if (current.signal.aborted || denied) return;
    detail.replaceChildren(el("p", error.message), action("Retry", () => inspect(path, render)));
  }
}
function select(name, options, value) {
  const field = el("select");
  field.name = name;
  for (const option of options) {
    const node = el("option", label(option));
    node.value = option;
    field.append(node);
  }
  field.value = value;
  const wrapper = el("label", label(name));
  wrapper.append(field);
  return wrapper;
}
function ticketForm(kind, title, help) {
  const form = el("form", undefined, "desk-update desk-ticket-form");
  form.dataset.ticketAction = kind;
  form.append(el("h4", title));
  if (help) empty(form, help);
  return form;
}

function ticketText(form, name, title, maxLength = 4000) {
  const field = el("textarea");
  field.name = name; field.required = true; field.rows = 4; field.maxLength = maxLength;
  const wrapper = el("label", title);
  wrapper.append(field);
  form.append(wrapper);
  return field;
}

function ticketAction(t, form, title, build, {primary = false, draft = ""} = {}) {
  const button = el("button", title, primary ? "primary" : "secondary");
  button.type = "submit";
  const feedback = el("p", undefined, "muted");
  feedback.setAttribute("role", "status");
  form.append(button, feedback);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (saving || denied || activeDetail !== "tickets/" + t.id) return;
    feedback.textContent = "";
    const body = build(new FormData(form), feedback);
    if (!body) return;
    const preserved = {};
    for (const field of detail.querySelectorAll("textarea")) {
      if (field.name !== draft && field.value) preserved[field.name] = field.value;
    }
    const controls = [...detail.querySelectorAll("input"), ...detail.querySelectorAll("select"),
      ...detail.querySelectorAll("textarea"), ...detail.querySelectorAll("button")];
    const wasDisabled = controls.map(field => field.disabled);
    saving = true;
    for (const field of controls) field.disabled = true;
    feedback.textContent = "Saving…";
    try {
      await api("tickets/" + t.id, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({version:t.updated_at,...body})});
      if (denied) return;
      await inspect("tickets/" + t.id, renderTicket);
      for (const field of detail.querySelectorAll("textarea")) {
        if (Object.hasOwn(preserved, field.name)) field.value = preserved[field.name];
      }
      if (view === "tickets") await loadList();
      if (!denied) notice({
        reply:"Customer reply submitted.", note:"Internal note added.", reopen:"Ticket reopened.",
        status:"Ticket status updated.", settings:"Priority and assignment updated.",
        recovery:"Recovery triage updated.",
      }[form.dataset.ticketAction] || "Ticket updated.");
    } catch (error) {
      if (!denied) {
        feedback.textContent = error.message + " If the result is uncertain, reload before retrying.";
        detail.append(action("Reload ticket", () => inspect("tickets/" + t.id, renderTicket)));
      }
    } finally {
      saving = false;
      if (!denied) controls.forEach((field, index) => { field.disabled = wasDisabled[index]; });
    }
  });
  detail.append(form);
}

function renderTicket(t, snapshot) {
  const terminal = ["resolved", "closed"].includes(t.status);
  const recentlyActive = t.in_app && !t.email_required && !terminal && t.customer_presence === "recent";
  detail.append(el("p", t.reference, "muted"), el("h2", t.subject));
  rows(detail, [
    ["Customer", t.email],
    ["Channel", t.email_required ? "Email follow-up required" : t.in_app ? "In-app support" : "Email"],
    ["Ticket activity", "Unknown", recentlyActive ? cell => showTicketPresence(cell, snapshot) : null],
    ["Category", label(t.category)], ["Status", label(t.status)], ["Priority", label(t.priority)],
    ["Assignment", t.assigned_to_me ? "Assigned to you" : t.assigned_to ? "Staff ID " + t.assigned_to : "Unassigned"],
    ["Opened", time(t.created_at)], ["Updated", time(t.updated_at)],
  ]);
  const links = el("div", undefined, "desk-actions");
  if (t.can_investigate !== false && t.account_id) links.append(action("Open workspace", () => inspect("customers/" + t.account_id, renderCustomer)));
  if (t.can_investigate !== false && t.project_id) links.append(action("Investigate project", () => inspect("projects/" + t.project_id, renderProject)));
  links.append(action("Refresh conversation", () => inspect("tickets/" + t.id, renderTicket)));
  detail.append(links);

  heading(detail, "Customer issue");
  block(detail, "Request", t.description);
  heading(detail, "Conversation");
  if (t.notes_truncated) empty(detail, "Showing the latest 50 entries.");
  if (!t.notes.length) empty(detail, "No replies or internal notes yet.");
  for (const n of t.notes) block(detail, (n.customer ? "Customer message" : n.public ? "Customer-facing staff reply" : "Internal note · Staff only") + " · " + time(n.created_at), n.content);
  const history = el("details"); history.append(el("summary", "Attached support conversation"));
  if (t.conversation_truncated) empty(history, "Showing the latest 40 messages.");
  if (!t.conversation.length) empty(history, "No conversation attached.");
  for (const m of t.conversation) block(history, label(m.role) + " · " + time(m.created_at), m.content);
  detail.append(history);

  heading(detail, "Customer satisfaction");
  if (!t.in_app) empty(detail, "Email support tickets do not collect satisfaction ratings.");
  else {
    rows(detail, [["In-app rating", t.satisfaction == null ? "Not rated" : t.satisfaction + "/5"]]);
    empty(detail, terminal
      ? "Signed-in customers can leave one rating from 1 to 5 on a resolved or closed in-app ticket."
      : "A signed-in customer can rate the in-app ticket once it is resolved or closed.");
  }

  if (t.can_modify_ticket === false) {
    if (t.can_claim_ticket) {
      const claim = ticketForm("settings", "Claim ticket", "Claim this ticket before making changes.");
      ticketAction(t, claim, "Claim ticket", () => ({assignment:"claim"}));
    } else empty(detail, "This ticket is read-only for your operator role. Ask a supervisor if a closed, unassigned ticket needs to be reopened.");
    return;
  }
  heading(detail, "Messages");
  if (!terminal) {
    const reply = ticketForm("reply", "Reply to customer");
    const channel = t.in_app ? select("channel", ["in_app", "email_required"], t.email_required ? "email_required" : "in_app") : null;
    const delivery = el("p", undefined, "muted");
    const deliveryText = () => {
      delivery.textContent = channel?.querySelector("select").value === "in_app"
        ? "Posts to the in-app ticket and emails a full copy to the customer."
        : "Emails the full reply to the customer. It remains available to staff on this ticket.";
    };
    if (channel) {
      reply.append(channel);
      channel.querySelector("select").addEventListener("change", deliveryText);
    }
    deliveryText(); reply.append(delivery);
    const replyText = ticketText(reply, "customer_reply", "Customer reply");
    ticketAction(t, reply, "Send customer reply", (values, feedback) => {
      const text = replyText.value.trim();
      if (!text) { feedback.textContent = "Enter a customer reply first."; return; }
      const viaApp = t.in_app && values.get("channel") === "in_app";
      if (!window.confirm(viaApp
        ? "Send this reply in the app and email a full copy to the customer?"
        : "Email this reply to the customer?")) return;
      const body = {note:text,reply:true};
      if (t.in_app && (values.get("channel") === "email_required") !== t.email_required) body.email_required = !viaApp;
      return body;
    }, {primary:true, draft:"customer_reply"});
  } else empty(detail, "Reopen this ticket before sending a customer reply.");

  if (t.status !== "closed") {
    const note = ticketForm("note", "Add internal note", "Staff only. This does not message or notify the customer.");
    const noteText = ticketText(note, "internal_note", "Internal note");
    ticketAction(t, note, "Add internal note", (_values, feedback) => {
      const text = noteText.value.trim();
      if (!text) { feedback.textContent = "Enter an internal note first."; return; }
      return {note:text,reply:false};
    }, {draft:"internal_note"});
  } else empty(detail, "Closed tickets are read-only until reopened.");

  heading(detail, "Ticket status");
  if (terminal) {
    empty(detail, t.status === "resolved" ? "The issue is marked solved." : "The ticket is closed. Keep a record of why it needs more work before reopening.");
    const reopen = ticketForm("reopen", "Reopen ticket", "Give a staff-only reason. The reason is kept with the ticket for audit.");
    const reason = ticketText(reopen, "reopen_reason", "Reason for reopening", 400);
    ticketAction(t, reopen, "Reopen ticket", (_values, feedback) => {
      const text = reason.value.trim();
      if (!text || text.length > 400) { feedback.textContent = "Enter a reopening reason of up to 400 characters."; return; }
      if (!window.confirm("Reopen this ticket and notify the customer of the status change? Your reason remains internal.")) return;
      return {reopen_reason:text};
    }, {draft:"reopen_reason"});
    if (t.status === "resolved") {
      const close = ticketForm("status", "Close resolved ticket", "Close the record when no more follow-up is needed.");
      ticketAction(t, close, "Close ticket", () => {
        if (!window.confirm("Close this resolved ticket and notify the customer?")) return;
        return {status:"closed"};
      });
    }
  } else {
    const status = ticketForm("status", "Change ticket status", "Resolve when the issue is solved. Close when work is ending without marking it solved. Status changes notify the customer.");
    status.append(select("status", [...activeStatuses, "resolved", "closed"], t.status));
    ticketAction(t, status, "Change status", (values, feedback) => {
      const value = values.get("status");
      if (!value || value === t.status) { feedback.textContent = "Choose a different status."; return; }
      if (!window.confirm("Set this ticket to " + label(value) + " and notify the customer?")) return;
      return {status:value};
    });
  }

  if (t.status === "closed") return;
  heading(detail, "Ticket management");
  const settings = ticketForm("settings", "Priority and assignment", "Urgent: active security issue or broad outage. High: an important workflow is blocked. Normal: routine requests and general questions.");
  settings.append(select("priority", priorityOptions, t.priority));
  if (!t.assigned_to || t.assigned_to_me) settings.append(select("assignment", ["keep", t.assigned_to_me ? "release" : "claim"], "keep"));
  const targets = (t.operators || []).filter(u => String(u.id) !== String(t.assigned_to));
  if (targets.length) {
    const transfer = el("select"); transfer.name = "assignee_id";
    const keep = el("option", "Keep current assignment"); keep.value = ""; transfer.append(keep);
    for (const user of targets) { const option = el("option", user.email); option.value = user.id; transfer.append(option); }
    const field = el("label", "Transfer ticket to"); field.append(transfer); settings.append(field);
  }
  ticketAction(t, settings, "Save priority and assignment", (values, feedback) => {
    const body = {};
    const priority = values.get("priority");
    if (priority && priority !== t.priority) body.priority = priority;
    if (["claim","release"].includes(values.get("assignment"))) body.assignment = values.get("assignment");
    if (values.get("assignee_id")) {
      if (body.assignment) { feedback.textContent = "Choose either a transfer or claim/release."; return; }
      body.assignment = "transfer"; body.assignee_id = values.get("assignee_id");
      if (!window.confirm("Transfer this ticket to the selected operator?")) return;
    }
    if (!Object.keys(body).length) { feedback.textContent = "No priority or assignment change selected."; return; }
    return body;
  });

  if (["account","security"].includes(t.category)) {
    heading(detail, "Account recovery triage");
    empty(detail, "Never request passwords, verification codes or recovery codes. Verify ownership independently through established account contacts; a matching email alone is not enough. This support desk cannot reset MFA.");
    rows(detail, [["Recovery stage", label(t.recovery_state || "not started")]]);
    if (t.assigned_to_me || t.can_review_recovery) {
      const recovery = ticketForm("recovery", "Record a recovery step", "Document which verification steps were completed, without including credentials or private evidence.");
      recovery.append(select("recovery_state", ["keep","awaiting_evidence",...(t.can_review_recovery ? ["review_required","declined"] : [])], "keep"));
      const recoveryText = ticketText(recovery, "recovery_note", "Internal recovery note");
      ticketAction(t, recovery, "Save recovery triage", (values, feedback) => {
        const stage = values.get("recovery_state"), text = recoveryText.value.trim();
        if (!stage || stage === "keep" || !text) { feedback.textContent = "Choose a recovery stage and add an internal triage note."; return; }
        return {recovery_state:stage,note:text,reply:false};
      }, {draft:"recovery_note"});
    }
  }
}
function renderAnnouncements(data) {
  detail.replaceChildren(el("h2","Customer communications"));
  empty(detail,"Notices appear on signed-in customer dashboards. Use the existing status page for incidents. Never include customer-specific information or credentials.");
  for (const item of data.announcements) {
    const state = item.withdrawn_at ? "Withdrawn" : new Date(item.expires_at) <= new Date() ? "Expired" : "Active";
    block(list,item.title + " · " + state,item.message + " · Expires " + time(item.expires_at));
    if (data.can_publish && state === "Active") list.append(action("Withdraw " + item.title, () => {
      if (window.confirm("Withdraw this customer notice?")) void saveAnnouncement({action:"withdraw",announcement_id:item.id});
    }));
  }
  if (!data.announcements.length) empty(list,"No announcements.");
  next = data.next_page; $("page-number").textContent = "Page " + page;
  $("prev-page").disabled = page <= 1; $("next-page").disabled = !next;
  if (!data.can_publish) {empty(detail,"Only supervisors can publish or withdraw.");return;}
  const form = el("form",undefined,"desk-update");
  const title = el("input"); title.required = true; title.maxLength = 120;
  const message = el("textarea"); message.required = true; message.maxLength = 1000; message.rows = 4;
  const duration = el("input"); duration.type = "number"; duration.min = "1"; duration.max = "30"; duration.value = "7"; duration.required = true;
  for (const [name,field] of [["Title",title],["Message (visible to all customers)",message],["Days visible",duration]]) {
    const wrapper = el("label",name); wrapper.append(field); form.append(wrapper);
  }
  form.append(el("button","Publish announcement","primary"));
  const publicationId = crypto.randomUUID();
  form.addEventListener("submit",event => {
    event.preventDefault();
    if (!saving && !denied && window.confirm("Publish this notice to all signed-in customers?")) {
      void saveAnnouncement({action:"publish",announcement_id:publicationId,title:title.value.trim(),message:message.value.trim(),duration_days:Number(duration.value)});
    }
  });
  detail.append(form);
}
async function saveAnnouncement(body) {
  if (saving || denied || view !== "announcements") return;
  saving = true;
  try {
    await api("announcements",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    if (!denied) {page=1;await loadList();notice("Announcement updated.");}
  } catch(error) {if (!denied) notice(error.message + " Refresh before retrying.",true);}
  finally {saving=false;}
}
function renderCommercial(data) {
  list.append(el("h2","Commercial settings"),el("p","Draft revision " + data.revision),el("p","Saved settings are proposals only. They do not change checkout, customer limits, retention or active subscriptions.","muted"),action("Reload settings",loadList));
  detail.replaceChildren(el("h2","Plan configuration"));
  const form = el("form",undefined,"desk-update");
  const fields = [];
  const names = {
    event_units:"Event allowance / credits",price_minor:"Price (pesewas, GHS)",
    active_projects:"Active projects / workspace",active_api_keys:"API keys / project",
    active_destinations:"Destinations / project",active_sources:"Incoming sources / project",
    active_routes:"Routing rules / project",reference_bindings:"Reference bindings / project",
    registration_keys:"Registration keys / project",retention_days:"Terminal retention (days)",
    advanced_routing:"Advanced routing",payload_transformations:"Payload transformations",
    slack_alerts:"Slack notifications",paid_notification_credits:"Paid notification credits",
    custom_webhook_alerts:"Custom webhook notifications",advanced_recovery:"Advanced recovery notifications",
    advanced_analytics:"Advanced analytics",quantity:"Pack quantity",amount_minor:"Pack price (pesewas, GHS)",
    project_hour_limit:"Paid alerts / project / hour",workspace_hour_limit:"Paid alerts / workspace / hour",
  };
  function addField(parent, group, name, value, optional = false) {
    const input = el("input");
    input.name = group + "." + name;
    input.disabled = !data.can_edit;
    if (typeof value === "boolean") {input.type="checkbox"; input.checked=value;}
    else {input.type="number"; input.step="1"; input.min="0"; input.required=!optional; input.value=value ?? "";}
    const caption = el("label",names[name] || label(name));
    caption.append(input); parent.append(caption);
    fields.push({group,name,input,boolean:typeof value === "boolean",optional});
  }
  for (const code of ["free","flex","team"]) {
    const section = el("fieldset");
    section.append(el("legend",code[0].toUpperCase()+code.slice(1)));
    for (const [name,value] of Object.entries(data.configuration.plans[code])) addField(section,code,name,value);
    form.append(section);
  }
  const pack = el("fieldset"); pack.append(el("legend","Optional notification credit pack"));
  for (const [name,value] of Object.entries(data.configuration.notification_pack)) addField(pack,"notification_pack",name,value,true);
  form.append(pack);
  if (data.can_edit) {
    const submit = el("button","Save draft","primary"); submit.type="submit"; form.append(submit);
    form.addEventListener("submit",async event => {
      event.preventDefault();
      if (saving || denied || view !== "commercial-settings") return;
      const configuration={plans:{free:{},flex:{},team:{}},notification_pack:{}};
      for (const {group,name,input,boolean,optional} of fields) {
        const raw=String(input.value).trim();
        const value=boolean?input.checked:optional&&!raw?null:Number(raw);
        if (!boolean && value!==null && (!raw || !Number.isSafeInteger(value))) {notice("Enter whole numbers or leave the optional pack blank.",true); return;}
        (group==="notification_pack"?configuration.notification_pack:configuration.plans[group])[name]=value;
      }
      if (!window.confirm("Save a new commercial policy draft? Live billing will not change.")) return;
      saving=true; submit.disabled=true;
      try {
        const saved=await api("commercial-settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({expected_revision:data.revision,configuration})});
        if (!denied) {list.replaceChildren(); renderCommercial(saved); notice("Draft saved. Not active in billing.");}
      } catch(error) {if(!denied) notice(error.message+" Reload settings before retrying.",true);}
      finally {saving=false; submit.disabled=false;}
    });
  } else empty(form,"Supervisor access is required to edit these settings.");
  detail.append(form);
  $( "page-number").textContent="Revision "+data.revision;
}

function renderReport(data) {
  const controls = el("div",undefined,"desk-actions");
  for (const days of [1,7,30]) {
    const button = action(days + " days",() => {filters.set("days",String(days)); loadList();});
    button.setAttribute("aria-pressed",String(days === data.days)); controls.append(button);
  }
  controls.append(action("Refresh report",loadList));
  list.append(controls);
  heading(list,"Tickets opened in the last " + data.days + " days");
  rows(list,[["Opened",data.opened],["Outstanding",data.outstanding],["Resolved or closed",data.resolved],["Received a staff reply",data.responded],["Average first response",data.avg_response == null ? "Not available" : Math.round(data.avg_response/60)+" min"],["Average time to resolution",data.avg_resolution == null ? "Not available" : Math.round(data.avg_resolution/60)+" min"],["Timed resolutions",data.timed_resolutions],["Customer satisfaction",data.satisfaction == null ? "Not rated" : data.satisfaction+"/5"],["Ratings",data.rated]]);
  detail.replaceChildren(el("h2","How these metrics are calculated"),el("p","Cohort of tickets opened in the selected rolling window. First public staff reply counts as response. Resolution times are measured only when recorded; historical unknowns are excluded. Reopening resets the resolution time. No infrastructure metrics are shown."));
  $("page-number").textContent = "As of " + time(data.as_of);
}
function renderCustomer(a) {
  detail.append(el("h2",a.name));
  rows(detail,[["Workspace ID",a.id],["Slug",a.slug],["Status",a.active ? "Enabled":"Disabled"],["Created",time(a.created_at)]]);
  heading(detail,"Members");
  if (!a.members.length) empty(detail,"No members.");
  for (const member of a.members) block(detail,member.user__email,label(member.role));
  if (a.members_truncated) empty(detail,"Showing first 50 members.");
  heading(detail,"Projects");
  if (!a.projects.length) empty(detail,"No projects.");
  for (const p of a.projects) detail.append(entry(p.name,p.active ? "Enabled":"Disabled",() => inspect("projects/" + p.id,renderProject)));
  if (a.projects_truncated) empty(detail,"Showing latest 50 projects.");
  heading(detail,"Recent support tickets");
  if (!a.tickets.length) empty(detail,"No linked tickets.");
  for (const t of a.tickets) detail.append(ticketEntry(t));
  if (a.tickets_truncated) empty(detail,"Showing latest 20 tickets.");
}
function renderProject(p) {
  detail.append(el("h2",p.name),action("Open workspace",() => inspect("customers/" + p.account_id,renderCustomer)));
  rows(detail,[["Project ID",p.id],["Status",p.active ? "Enabled":"Disabled"],["Plan",p.subscription?.plan_code],["Subscription",p.subscription?.status],["Period ends",time(p.subscription?.current_period_end)]]);
  heading(detail,"Recent deliveries (up to 20) · " + label(p.data_source));
  const lookup = el("form",undefined,"desk-update");
  const input = el("input"); input.required = true; input.placeholder = "Delivery UUID";
  input.pattern = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
  const lookupLabel = el("label","Find delivery in this project"); lookupLabel.append(input);
  lookup.append(lookupLabel,el("button","Inspect delivery","secondary"));
  lookup.addEventListener("submit",event => {event.preventDefault(); if (!saving && !denied) inspect("projects/" + p.id + "/events/" + input.value.trim().toLowerCase(),e => renderEvent(e,p.id));});
  detail.append(lookup);
  if (!p.events.length) empty(detail,"No retained delivery records in this data source.");
  for (const e of p.events) detail.append(entry(label(e.status) + " · " + e.attempt_count + " attempts",e.id + " · " + time(e.created_at),() => inspect("projects/" + p.id + "/events/" + e.id,x => renderEvent(x,p.id))));
  heading(detail,"Recent charges (up to 20)");
  if (!p.charges.length) empty(detail,"No recorded charges.");
  for (const c of p.charges) block(detail,c.currency + " " + (c.amount_minor/100).toFixed(2) + " · " + label(c.status),c.id + " · " + c.plan_code + " · " + time(c.occurred_at));
  heading(detail,"Recent refunds (up to 20)");
  if (!p.refunds.length) empty(detail,"No recorded refunds.");
  for (const r of p.refunds) block(detail,r.currency + " " + (r.amount_minor/100).toFixed(2) + " · " + label(r.status) + (r.requires_review ? " · Review required":""),r.id + " · " + time(r.updated_at));
}
function renderEvent(e, project) {
  detail.append(el("h2","Delivery investigation"),action("Back to project",() => inspect("projects/" + project,renderProject)));
  rows(detail,[["Event ID",e.id],["Data source",label(e.data_source)],["Status",label(e.status)],["Attempts",e.attempt_count],["Accepted",time(e.created_at)],["Next attempt",time(e.next_attempt_at)]]);
  heading(detail,"Delivery attempts (up to 30)");
  if (!e.attempts.length) empty(detail,"No attempts recorded.");
  for (const a of e.attempts) block(detail,"Attempt " + a.attempt_number + " · HTTP " + (a.status_code ?? "—") + " · " + (a.duration_ms ?? "—") + " ms",time(a.created_at) + " · " + (a.reason || "Accepted by receiver."));
}
for (const button of document.querySelectorAll("[data-view]")) button.addEventListener("click",() => setView(button.dataset.view));
for (const id of ["ticket-filter","customer-filter"]) $(id).addEventListener("submit",event => {
  event.preventDefault(); if (saving || denied) return;
  filters = new URLSearchParams();
  for (const [key,value] of new FormData(event.currentTarget)) if (String(value).trim()) filters.set(key,String(value).trim());
  page = 1; resetDetail(); loadList();
});
$("prev-page").addEventListener("click",() => {if (!saving && page > 1) {page--; resetDetail(); loadList();}});
$("next-page").addEventListener("click",() => {if (!saving && next) {page = next; resetDetail(); loadList();}});
loadList();
