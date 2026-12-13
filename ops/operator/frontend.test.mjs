import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const source = readFileSync(new URL("./public/app.mjs", import.meta.url), "utf8");
const html = readFileSync(new URL("./public/index.html", import.meta.url), "utf8");
class Node {
  constructor() { this.children = []; this.dataset = {}; this.attrs = new Map(); this.listeners = {}; this.textContent = ""; this.hidden = false; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; this.textContent = ""; }
  setAttribute(key, value) { this.attrs.set(key, value); }
  getAttribute(key) { return this.attrs.get(key); }
  removeAttribute(key) { this.attrs.delete(key); }
  toggleAttribute(key, enabled) { if (enabled) this.attrs.set(key, ""); else this.attrs.delete(key); }
  addEventListener(key, handler) { this.listeners[key] = handler; }
  closest() { return this; }
  querySelectorAll(tag) { return this.children.flatMap(child => [...(child.tag === tag ? [child] : []), ...child.querySelectorAll(tag)]); }
  querySelector(tag) { return this.querySelectorAll(tag)[0]; }
}
const analytics = {
  as_of: "2026-11-29T10:00:00Z", start: "2026-11-29T00:00:00Z", days: 7,
  test_workspaces_excluded: 0, retention_days: 30,
  delivery: { accepted: 1, delivered: 1, failed: 0, recovered: 0, waiting: 0, success_rate: 100,
    daily: [{date:"2026-11-29",accepted:1,delivered:1,failed:0,recovered:0}],
    queue: { due: 0, scheduled: 0, delivering: 0, expired: 0, oldest_due_seconds: null } },
  growth: { signups: 0, new_workspaces: 0, active_workspaces: 1, activated_workspaces: 0 },
  billing: { charges_minor: 0, refunds_minor: 0, refunds_for_review: 0, team_expiring: 0, flex_remaining: 0 },
  support: { open: 0, urgent: 0 },
};
const health = { as_of: analytics.as_of, service: {state:"operational",checks:{database:true,cache:true,delivery_pipeline:true}},
  backup: {state:"verified",verified_at:analytics.as_of} };
const settle = () => new Promise(resolve => setImmediate(resolve));

function start() {
  const nodes = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], new Node()]));
  nodes.report.hidden = nodes["health-report"].hidden = true;
  const periods = ["1","7","30"].map(days => Object.assign(new Node(), {dataset:{days}}));
  const calls = [];
  const responses = { report: Response.json(analytics), health: Response.json(health) };
  const document = {
    getElementById: id => nodes[id],
    querySelectorAll: () => periods,
    createElement: tag => Object.assign(new Node(), {tag}),
    addEventListener() {},
    hidden: false,
  };
  vm.runInNewContext(source, {
    document, Intl, Date, AbortController, setTimeout, clearTimeout,
    fetch: async url => { calls.push(url); const key = url === "/api/health" ? "health" : "report"; return responses[key]; },
  });
  return { nodes, responses, calls };
}
test("health refresh does not rerun historical analytics and a transient report failure preserves the snapshot", async () => {
  const {nodes,responses,calls} = start();
  await settle();
  assert.equal(nodes.report.hidden,false);
  assert.equal(nodes["health-report"].hidden,false);
  responses.health = Response.json(health);
  await nodes["health-refresh"].listeners.click();
  assert.equal(calls.filter(url => url.startsWith("/api/overview")).length,1);
  responses.report = new Response(null,{status:503});
  await nodes.refresh.listeners.click();
  assert.equal(nodes.report.hidden,false);
  assert.match(nodes.message.textContent,/stale data/);
  assert.equal(nodes["health-report"].hidden,false);
});
test("overview labels Django-only figures without treating an empty ready queue as healthy", async () => {
  const { nodes } = start();
  await settle();
  assert.match(html, /Current snapshot · Django only/);
  assert.match(html, /exclude Go traffic/);
  assert.match(html, /Go activity is not included/);
  const labels = id => nodes[id].children.flatMap(row => row.children.map(child => child.textContent));
  assert.ok(labels("queue-kpis").includes("No Django deliveries ready"));
  assert.ok(labels("delivery-kpis").includes("Accepted Django events"));
  assert.ok(labels("growth-kpis").includes("Workspaces sending Django events"));
  assert.match(nodes["attention-list"].children[0].textContent, /Go delivery is not included/);
  assert.match(source, /"runtime_scope"/);
  assert.match(source, /hookstride-django-delivery-/);
});
test("authorization rejection clears both reports and disables actions", async () => {
  const {nodes,responses} = start();
  await settle();
  responses.health = new Response(null,{status:403});
  await nodes["health-refresh"].listeners.click();
  assert.equal(nodes.report.hidden,true);
  assert.equal(nodes["health-report"].hidden,true);
  assert.equal(nodes["delivery-kpis"].children.length,0);
  assert.equal(nodes["service-kpis"].children.length,0);
  assert.equal(nodes.export.disabled,true);
  assert.equal(nodes["overview-access-retry"].hidden,false);
  assert.match(html, /id="overview-access-retry"[^>]+href="\/overview"[^>]+hidden/);
});


const deskSource = readFileSync(new URL("./public/desk.mjs", import.meta.url), "utf8");
const deskHtml = readFileSync(new URL("./public/desk.html", import.meta.url), "utf8");
const ticketId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const operatorId = "42";
const reportData = {
  days:7, as_of:analytics.as_of, opened:4, outstanding:2, resolved:2,
  responded:3, avg_response:300, avg_resolution:1800, timed_resolutions:2,
  satisfaction:4.5, rated:2,
};
const ticket = {
  id:ticketId, reference:"HS-AAAAAAAAAAAA", subject:"Account issue", email:"customer@example.test",
  description:"Review account access.", category:"account", priority:"normal", status:"open",
  assigned_to:1, assigned_to_me:true, in_app:true, email_required:true,
  recovery_state:"awaiting_evidence", operators:[{id:operatorId,email:"other@example.test"}],
  can_review_recovery:false, created_at:analytics.as_of, updated_at:analytics.as_of,
  satisfaction:null, notes:[], conversation:[],
};
class DeskNode extends Node {
  constructor(tag) { super(); this.tag = tag; this.value = ""; this.checked = false; }
  reset() {}
  scrollIntoView() {}
  get elements() {
    return ["input","select","textarea","button"].flatMap(tag => this.querySelectorAll(tag));
  }
}
const flatten = node => [node, ...node.children.flatMap(flatten)];
const findText = (node, text) => flatten(node).find(item => item.textContent === text);
const field = (node, name) => flatten(node).find(item => item.name === name);

function startDesk({ supervisor = false, ticketData = {}, confirm = () => true, ticketGate } = {}) {
  const currentTicket = {...ticket,...ticketData};
  const nodes = Object.fromEntries([...deskHtml.matchAll(/\bid="([^"]+)"/g)]
    .map(match => [match[1],new DeskNode("div")]));
  const tabs = ["tickets","customers","announcements","support-reports","audit","commercial-settings"]
    .map(view => Object.assign(new DeskNode("button"),{dataset:{view}}));
  const calls = [];
  let denied = false, unavailable = false;
  const notices = [];
  let now = Date.parse(analytics.as_of), timerIndex = 0;
  const timers = new Map(), pageEvents = {}, windowEvents = {};
  class DeskClock extends Date { static now() { return now; } }
  const document = {
    visibilityState:"visible",
    addEventListener:(name, listener) => { pageEvents[name] = listener; },
    getElementById:id => nodes[id],
    querySelectorAll:() => tabs,
    createElement:tag => new DeskNode(tag),
  };
  class FakeFormData {
    constructor(form) {
      this.fields = form.elements.filter(item => item.name && !item.disabled);
    }
    get(name) { return this.fields.find(item => item.name === name)?.value ?? null; }
    *[Symbol.iterator]() { for (const item of this.fields) yield [item.name,item.value]; }
  }
  vm.runInNewContext(deskSource,{
    document, URLSearchParams, AbortController, Date:DeskClock, FormData:FakeFormData,
    performance:{now:()=>now},
    setTimeout:(fn, delay) => { const id = ++timerIndex; timers.set(id,{fn,due:now+delay}); return id; },
    clearTimeout:id => timers.delete(id),
    crypto:{randomUUID:()=>ticketId},
    window:{confirm,matchMedia:()=>({matches:false}),addEventListener:(name,listener)=>{windowEvents[name]=listener;}},
    fetch:async (path,options) => {
      const body = options.body ? JSON.parse(options.body) : null;
      calls.push({path,body});
      if (denied) return new Response(null,{status:403});
      if (unavailable) return new Response(null,{status:503});
      if (path === "/api/commercial-settings") {
        return Response.json({revision:body?2:1,can_edit:supervisor,state:"draft",live_activation_available:false,configuration:body?.configuration ?? {"plans":{"free":{"event_units":50000,"price_minor":0,"active_projects":1,"active_api_keys":3,"active_destinations":3,"active_sources":2,"active_routes":5,"reference_bindings":100,"registration_keys":1,"retention_days":7,"advanced_routing":false,"payload_transformations":false,"slack_alerts":false,"paid_notification_credits":false,"custom_webhook_alerts":false,"advanced_recovery":false,"advanced_analytics":false},"flex":{"event_units":25000,"price_minor":3000,"active_projects":3,"active_api_keys":10,"active_destinations":10,"active_sources":5,"active_routes":25,"reference_bindings":1000,"registration_keys":3,"retention_days":30,"advanced_routing":true,"payload_transformations":true,"slack_alerts":true,"paid_notification_credits":true,"custom_webhook_alerts":false,"advanced_recovery":false,"advanced_analytics":false},"team":{"event_units":250000,"price_minor":19900,"active_projects":10,"active_api_keys":25,"active_destinations":25,"active_sources":15,"active_routes":100,"reference_bindings":10000,"registration_keys":10,"retention_days":90,"advanced_routing":true,"payload_transformations":true,"slack_alerts":true,"paid_notification_credits":true,"custom_webhook_alerts":true,"advanced_recovery":true,"advanced_analytics":true}},"notification_pack":{"quantity":null,"amount_minor":null,"project_hour_limit":null,"workspace_hour_limit":null}}});
      }
      if (path.startsWith("/api/support-reports?")) {
        const days = Number(new URL(path,"https://ops.example.test").searchParams.get("days") || 7);
        return Response.json({...reportData,days});
      }
      if (path.startsWith("/api/announcements")) {
        if (body?.action === "publish") notices.push({
          id:body.announcement_id,title:body.title,message:body.message,
          expires_at:"2099-01-01T00:00:00Z",withdrawn_at:null,
        });
        if (body?.action === "withdraw") notices[0].withdrawn_at=analytics.as_of;
        return Response.json({announcements:notices,next_page:null,can_publish:supervisor});
      }
      if (path.startsWith("/api/audit?")) return Response.json({entries:[{
        action_time:analytics.as_of,user_id:"782",object_id:"20A",change_message:"ops:<img src=x onerror=alert(1)>",
      }],next_page:null});
      if (path === "/api/tickets/"+ticketId) {
        if (ticketGate) await ticketGate;
        return Response.json(currentTicket);
      }
      return Response.json({tickets:[currentTicket],next_page:null});
    },
  });
  return {
    nodes,calls,notices,tabs,
    deny:()=>{denied=true;},
    outage:value=>{unavailable=value;},
    tick(ms) {
      now += ms;
      for (const [id,timer] of timers) if (timer.due <= now) { timers.delete(id); timer.fn(); }
    },
    visibility(state) { document.visibilityState = state; pageEvents.visibilitychange(); },
    pageEvent(name) { windowEvents[name](); },
    activeTimers:()=>timers.size,
    async tab(name) { tabs.find(item => item.dataset.view === name).listeners.click(); await settle(); },
    async openTicket() {
      nodes["desk-list"].querySelector("button").listeners.click();
      await settle();
    },
  };
}

test("desk exposes report periods and refresh, and clears private content on access rejection", async () => {
  const app = startDesk();
  await settle();
  await app.tab("support-reports");
  const list = app.nodes["desk-list"];
  assert.ok(findText(list,"Tickets opened in the last 7 days"));
  assert.equal(findText(list,"7 days").getAttribute("aria-pressed"),"true");
  findText(list,"30 days").listeners.click();
  await settle();
  assert.equal(findText(list,"30 days").getAttribute("aria-pressed"),"true");
  assert.ok(app.calls.at(-1).path.includes("days=30"));
  app.deny();
  findText(list,"Refresh report").listeners.click();
  await settle();
  assert.equal(app.nodes["desk-content"].hidden,true);
  assert.equal(app.nodes["desk-access-retry"].hidden,false);
  assert.match(deskHtml, /id="desk-access-retry"[^>]+href="\/"[^>]+hidden/);
  assert.equal(list.children.length,0);
  assert.equal(app.nodes["desk-detail"].children.length,0);
  assert.ok(app.tabs.every(item=>item.disabled));
});

const deskForm = (detail, kind) => detail.querySelectorAll("form").find(form => form.dataset.ticketAction === kind);
const submit = form => form.listeners.submit({preventDefault() {}});
const mutations = app => app.calls.filter(call => call.body).map(call => call.body);

test("ticket-only operators see only permitted actions and can claim before changing a ticket", async () => {
  const app = startDesk({ticketData:{can_modify_ticket:false,can_claim_ticket:true,can_investigate:false,account_id:"workspace",project_id:"project",assigned_to:null,assigned_to_me:false}});
  await settle(); await app.openTicket();
  const detail = app.nodes["desk-detail"];
  assert.equal(findText(detail,"Open workspace"),undefined);
  assert.equal(findText(detail,"Investigate project"),undefined);
  assert.deepEqual(detail.querySelectorAll("form").map(form=>form.dataset.ticketAction),["settings"]);
  await submit(deskForm(detail,"settings"));
  assert.deepEqual(mutations(app),[{version:ticket.updated_at,assignment:"claim"}]);
  const readonly = startDesk({ticketData:{status:"closed",can_modify_ticket:false,can_claim_ticket:false,can_investigate:false}});
  await settle(); await readonly.openTicket();
  assert.equal(readonly.nodes["desk-detail"].querySelectorAll("form").length,0);
  assert.equal(mutations(readonly).length,0);
});

test("desk keeps customer replies and internal notes separate and preserves an unrelated draft", async () => {
  const prompts = [];
  const app = startDesk({ticketData:{customer_presence:"recent"},confirm:prompt => { prompts.push(prompt); return true; }});
  await settle();
  await app.openTicket();
  const detail = app.nodes["desk-detail"];
  const reply = deskForm(detail, "reply"), note = deskForm(detail, "note");
  assert.ok(findText(reply,"Emails the full reply to the customer. It remains available to staff on this ticket."));
  assert.ok(findText(detail,"Unknown"));
  field(note,"internal_note").value = "Private working notes";
  field(reply,"customer_reply").value = "Customer-facing response";
  const channel = field(reply,"channel");
  channel.value = "in_app";
  channel.listeners.change({target:channel});
  assert.ok(findText(reply, "Posts to the in-app ticket and emails a full copy to the customer."));
  await submit(reply);
  assert.deepEqual(mutations(app), [{version:ticket.updated_at,note:"Customer-facing response",reply:true,email_required:false}]);
  assert.match(prompts[0], /email a full copy/);
  const refreshedNote = deskForm(detail,"note");
  assert.equal(field(refreshedNote,"internal_note").value,"Private working notes");
  await submit(refreshedNote);
  assert.deepEqual(mutations(app).at(-1), {version:ticket.updated_at,note:"Private working notes",reply:false});
  assert.equal(prompts.length,1);
  assert.equal(detail.querySelectorAll("input").some(input=>input.name==="reply"), false);
});

test("desk transfer and recovery controls retain ticket version and never send the reply or note draft", async () => {
  const app = startDesk();
  await settle();
  await app.openTicket();
  const detail = app.nodes["desk-detail"], settings = deskForm(detail,"settings");
  field(deskForm(detail,"reply"),"customer_reply").value = "Customer draft";
  field(deskForm(detail,"note"),"internal_note").value = "Private draft";
  field(settings,"assignee_id").value = operatorId;
  await submit(settings);
  assert.deepEqual(mutations(app), [{assignment:"transfer",assignee_id:operatorId,version:ticket.updated_at}]);
  const recovery = deskForm(detail, "recovery");
  assert.equal(field(recovery,"recovery_state").querySelectorAll("option")
    .some(item=>item.value==="review_required"),false);
  field(recovery,"recovery_state").value = "awaiting_evidence";
  await submit(recovery);
  assert.equal(mutations(app).length,1);
  field(recovery,"recovery_note").value = "Independent evidence requested.";
  await submit(recovery);
  assert.deepEqual(mutations(app).at(-1), {version:ticket.updated_at,recovery_state:"awaiting_evidence",note:"Independent evidence requested.",reply:false});
});

test("closed tickets require a confirmed, private reopen reason, while resolved tickets can be closed", async () => {
  let confirm = false;
  const app = startDesk({ticketData:{status:"closed",customer_presence:"recent",satisfaction:4},confirm:()=>confirm});
  await settle(); await app.openTicket();
  const detail = app.nodes["desk-detail"];
  assert.ok(findText(detail, "Unknown"));
  assert.ok(findText(detail, "4/5"));
  assert.deepEqual(detail.querySelectorAll("form").map(form=>form.dataset.ticketAction), ["reopen"]);
  const reopen = deskForm(detail, "reopen"), reason = field(reopen,"reopen_reason");
  assert.equal(reason.maxLength,400);
  await submit(reopen);
  assert.equal(mutations(app).length,0);
  reason.value = "  Customer provided a new incident reference.  ";
  await submit(reopen);
  assert.equal(mutations(app).length,0);
  confirm = true;
  await submit(reopen);
  assert.deepEqual(mutations(app), [{version:ticket.updated_at,reopen_reason:"Customer provided a new incident reference."}]);
  const resolved = startDesk({ticketData:{status:"resolved",in_app:false}});
  await settle(); await resolved.openTicket();
  const resolvedDetail = resolved.nodes["desk-detail"];
  assert.ok(findText(resolvedDetail, "Email support tickets do not collect satisfaction ratings."));
  assert.ok(findText(resolvedDetail,"Unknown"));
  assert.ok(deskForm(resolvedDetail,"note"));
  await submit(deskForm(resolvedDetail,"status"));
  assert.deepEqual(mutations(resolved), [{version:ticket.updated_at,status:"closed"}]);
});

test("desk only shows recent customer activity on an active in-app ticket", async () => {
  const app = startDesk({ticketData:{status:"open",in_app:true,email_required:false,customer_presence:"recent"}});
  await settle(); await app.openTicket();
  assert.ok(findText(app.nodes["desk-detail"],"Customer recently opened this ticket"));
});

test("desk expires recent activity without polling and does not restore it on tab return", async () => {
  const app = startDesk({ticketData:{in_app:true,email_required:false,customer_presence:"recent"}});
  await settle(); await app.openTicket();
  const detail = app.nodes["desk-detail"];
  const requestCount = app.calls.length;
  assert.ok(findText(detail,"Customer recently opened this ticket"));
  app.tick(9_999);
  assert.ok(findText(detail,"Customer recently opened this ticket"));
  app.tick(1);
  assert.ok(findText(detail,"Unknown"));
  assert.equal(app.calls.length,requestCount);
  await app.openTicket();
  assert.ok(findText(detail,"Customer recently opened this ticket"));
  app.visibility("hidden");
  app.visibility("visible");
  assert.ok(findText(detail,"Unknown"));
  assert.equal(app.activeTimers(),0);
  await app.openTicket();
  app.pageEvent("pagehide");
  app.pageEvent("pageshow");
  assert.ok(findText(detail,"Unknown"));
  await app.openTicket();
  await app.tab("audit");
  assert.equal(app.activeTimers(),0);
});

test("desk never lights up a stale or backgrounded detail response", async () => {
  for (const background of [false,true]) {
    let release;
    const ticketGate = new Promise(resolve => { release = resolve; });
    const app = startDesk({ticketData:{in_app:true,email_required:false,customer_presence:"recent"},ticketGate});
    await settle();
    const pending = app.openTicket();
    if (background) {
      app.visibility("hidden");
      app.visibility("visible");
    } else app.tick(12_000);
    release();
    await pending;
    assert.ok(findText(app.nodes["desk-detail"],"Unknown"));
    assert.equal(app.activeTimers(),0);
  }
});

test("operator activity details use only existing audit list data, as escaped text", async () => {
  const app = startDesk();
  await settle(); await app.tab("audit");
  const detail = app.nodes["desk-detail"];
  assert.ok(findText(detail,"Select an activity entry to view its audit metadata."));
  const before = app.calls.length;
  app.nodes["desk-list"].querySelector("button").listeners.click();
  await settle();
  assert.equal(app.calls.length,before);
  assert.ok(findText(detail,"Read-only audit metadata. Customer messages and sensitive records are not shown here."));
  assert.ok(findText(detail,"ops:<img src=x onerror=alert(1)>"));
  assert.ok(findText(detail,"20A"));
  assert.equal(detail.querySelectorAll("img").length,0);
});

test("desk announcements are read-only for staff and supervisor publication is plain text", async () => {
  const staff = startDesk();
  await settle();
  await staff.tab("announcements");
  assert.ok(findText(staff.nodes["desk-detail"],"Only supervisors can publish or withdraw."));
  assert.equal(staff.nodes["desk-detail"].querySelector("form"),undefined);
  const app = startDesk({supervisor:true});
  await settle();
  await app.tab("announcements");
  const detail = app.nodes["desk-detail"], list = app.nodes["desk-list"];
  const form = detail.querySelector("form");
  form.querySelector("input").value = "Release notice";
  form.querySelector("textarea").value = "<img src=x onerror=alert(1)>";
  form.listeners.submit({preventDefault(){}});
  await settle();
  const publication = app.calls.find(call=>call.body)?.body;
  assert.equal(publication.action,"publish");
  assert.equal(publication.announcement_id,ticketId);
  assert.equal(publication.message,"<img src=x onerror=alert(1)>");
  assert.equal(list.querySelectorAll("img").length,0);
  assert.ok(findText(list,"Release notice · Active"));
  findText(list,"Withdraw Release notice").listeners.click();
  await settle();
  assert.equal(app.calls.filter(call=>call.body).at(-1).body.action,"withdraw");
  assert.ok(findText(list,"Release notice · Withdrawn"));
});


test("desk distinguishes an API outage from denied access and retries without sign-in", async () => {
  const app = startDesk();
  app.nodes["desk-access-retry"].hidden = true;
  await settle();
  app.outage(true);
  await app.tab("announcements");
  assert.match(app.nodes["desk-message"].textContent,/Support API temporarily unavailable/);
  assert.notEqual(app.nodes["desk-content"].hidden,true);
  assert.equal(app.nodes["desk-access-retry"].hidden,true);
  assert.ok(app.tabs.every(item=>!item.disabled));
  app.outage(false);
  findText(app.nodes["desk-list"],"Retry").listeners.click();
  await settle();
  assert.ok(findText(app.nodes["desk-list"],"No announcements."));
  assert.equal(app.nodes["desk-message"].textContent,"");
  assert.equal(app.calls.filter(call=>call.body).length,0);
});

test("commercial editor saves only an exact-version draft and staff cannot edit", async () => {
  const app=startDesk({supervisor:true});
  await settle(); await app.tab("commercial-settings");
  const detail=app.nodes["desk-detail"];
  assert.ok(findText(app.nodes["desk-list"],"Draft revision 1"));
  field(detail,"team.price_minor").value="20900";
  const form=detail.querySelector("form");
  await form.listeners.submit({preventDefault(){}});
  const saved=app.calls.find(call=>call.path==="/api/commercial-settings"&&call.body);
  assert.equal(saved.body.expected_revision,1);
  assert.equal(saved.body.configuration.plans.team.price_minor,20900);
  assert.ok(findText(app.nodes["desk-list"],"Draft revision 2"));
  const staff=startDesk();
  await settle(); await staff.tab("commercial-settings");
  assert.equal(field(staff.nodes["desk-detail"],"team.price_minor").disabled,true);
  assert.equal(findText(staff.nodes["desk-detail"],"Save draft"),undefined);
});
