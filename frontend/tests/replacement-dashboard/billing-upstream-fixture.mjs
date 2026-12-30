// Synthetic signed browser -> real BFF -> loopback TLS control fixture only.
// Never invokes a payment service or accepts an actual credential.
const scenarios = new Map([
  ["whrctl_billing_team_downgrade_fixture_only", "downgrade"],
  ["whrctl_billing_team_disable_fixture_only", "disable"],
  ["whrctl_billing_team_nonrenewing_fixture_only", "nonrenewing"],
  ["whrctl_billing_team_flex_fixture_only", "flex"],
  ["whrctl_billing_team_pending_fixture_only", "pending"],
  ["whrctl_billing_team_reconciliation_fixture_only", "reconciliation"],
  ["whrctl_billing_team_custom_fixture_only", "custom"],
  ["whrctl_billing_team_legacy_eligible_fixture_only", "legacy-eligible"],
  ["whrctl_billing_team_legacy_active_fixture_only", "legacy-active"],
  ["whrctl_billing_team_active_flex_fixture_only", "active-flex"],
  ["whrctl_billing_team_free_lower_fixture_only", "free-lower"],
  ["whrctl_billing_team_missing_free_fixture_only", "missing-free"],
  ["whrctl_billing_team_invalid_free_fixture_only", "invalid-free"],
]);
const stopped = new Set();
const paidEnd = "2027-01-27T18:56:23Z";
const possibleWait = "2027-02-01T00:00:00Z";

export async function billingFixture(request, response) {
  const auth = request.headers.authorization;
  const scenario = scenarios.get(auth?.replace(/^Bearer /,""));
  const usdOnly = auth === "Bearer whrctl_billing_usd_owner_fixture_only" ||
    Boolean(scenario && !scenario.startsWith("legacy-"));
  if (!scenario && !usdOnly && auth !== "Bearer whrctl_billing_owner_fixture_only") return false;
  const paidTeam = Boolean(scenario && !["legacy-eligible","reconciliation","active-flex","free-lower","missing-free","invalid-free"].includes(scenario));
  const activeFlex = scenario === "active-flex";
  const plan = scenario === "custom" ? "custom" : paidTeam ? "team" : activeFlex ? "flex" : "free";
  const renewalConfigured = ["downgrade","disable","flex","pending"].includes(scenario) && !stopped.has(scenario);
  const state = scenario === "custom" ? "contract_managed" : (scenario === "flex" || activeFlex) ? "retain_flex" :
    scenario === "pending" ? "payment_pending" : scenario === "reconciliation" ? "reconciliation_pending" :
    !paidTeam ? "current_free" : renewalConfigured ? "available" : "nonrenewing";
  const downgrade = {
    schema:"team-downgrade-v1",target_plan:"free",current_plan:plan,state,
    paid_until:paidTeam || scenario === "reconciliation" ? paidEnd : null,
    possible_go_wait_until:plan === "team" || scenario === "reconciliation" ? possibleWait : null,
  };
  const teamChange = {
    active:paidTeam,paid_until:paidTeam ? paidEnd : null,renewal_configured:renewalConfigured,
    renewal_enabled:renewalConfigured && scenario!=="pending",renewal_consent_pending:scenario==="pending",
    payment_pending:scenario === "pending",next_plan:scenario === "flex" ? "flex" : "free",
  };
  const account = "22222222-2222-2222-2222-222222222222";
  const id = "11111111-1111-1111-1111-111111111111";
  const root = "/control/v2/projects/" + id + "/";
  const usage = {
    allowance_type:activeFlex ? "credits" : "monthly", allowance_window:paidTeam ? "prepaid_period" : activeFlex ? "credits" : "calendar_month", effective_plan:paidTeam ? "team" : activeFlex ? "flex" : "free",
    event_quota:paidTeam ? 250000 : activeFlex ? null : ["free-lower","missing-free","invalid-free"].includes(scenario) ? 1234 : 50000,
    events_remaining:paidTeam ? 249999 : activeFlex ? null : ["free-lower","missing-free","invalid-free"].includes(scenario) ? 1234 : 50000,
    workspace_monthly_events:paidTeam ? 1 : 0, flex_credits_remaining:scenario === "flex" || activeFlex ? 120 : null,
    workspace_events_accepted:paidTeam ? 1 : 0, workspace_go_events_reconciled:0, workspace_go_events_reserved:1000,
  };
  function send(status, value) {
    response.statusCode = status;
    response.end(JSON.stringify(value));
    return true;
  }
  if (scenario && request.method === "POST" && request.url === root+"billing/workspace-downgrade/") {
    let raw="";
    for await(const chunk of request) raw+=chunk;
    const body=JSON.parse(raw);
    if (!["downgrade","disable"].includes(scenario) ||
        body.target_plan!=="free" || body.expected_paid_until!==paidEnd ||
        body.confirm!==true || Object.keys(body).length!==3)
      return send(409,{detail:"Fixture downgrade not authorized."});
    stopped.add(scenario);
    return send(200,{workspace_downgrade:{...downgrade,state:"nonrenewing"}});
  }
  if (scenario && request.method === "DELETE" && request.url === root+"billing/workspace-team-renewal/") {
    if (!renewalConfigured) return send(409,{detail:"Fixture renewal not enabled."});
    stopped.add(scenario);
    return send(200,{...teamChange,renewal_configured:false,renewal_enabled:false,renewal_consent_pending:false});
  }
  if (scenario === "nonrenewing" && request.method === "POST") {
    if (request.url === root+"billing/usd-quote/") return send(201,{
      rates_attribution_url:"https://www.exchangerate-api.com",plan_code:"team",flex_bundles:1,
      list_amount_minor:3500,list_currency:"USD",credits_per_purchase:0,monthly_event_quota:250000,
      quote_id:"11111111-1111-1111-1111-111111111111",currency:"GHS",amount_minor:42000,
      expires_at:new Date(Date.now()+300000).toISOString(),team_renewal_available:true,
    });
    if (request.url === root+"billing/usd-checkout/") return send(409,{detail:"Quote expired."});
  }
  if (scenario === "legacy-eligible" && request.method === "POST" && request.url === root+"billing/checkout/") {
    let raw="";
    for await(const chunk of request) raw+=chunk;
    const body=JSON.parse(raw);
    if (body.plan_code!=="team" || body.auto_renew!==true ||
        body.expected_plan_amount_minor!==17300 || body.expected_plan_currency!=="GHS" ||
        Object.keys(body).length!==4) return send(409,{detail:"Exact recurring checkout consent required."});
    return send(200,{authorization_url:"https://checkout.paystack.com/synthetic-renewal-consent-only"});
  }
  if (request.method === "POST" && request.url.startsWith(root+"billing/pricing-preview/")) {
    let raw="";
    for await (const chunk of request) raw+=chunk;
    const body=JSON.parse(raw);
    const selection={plan:"custom",event_units:1000000,workspace_projects:12,retention_days:90,delivery_capacity_per_second:50};
    if (request.url.endsWith("/verify/") ? body.quote!=="fixture-quote" :
        Object.entries(selection).some(([key,value])=>body[key]!==value)) return send(400,{});
    return send(200,{...selection,line_items:[{code:"base",amount_cents:10000},{code:"additional_projects",amount_cents:400}],amount_cents:10400,quote:"fixture-quote",currency:"USD",
      payment_available:false,commercial_review_required:true});
  }
  if (request.method === "GET") switch (request.url) {
    case "/control/v2/me/": return send(200, {user:{id:12, email:"fixture@example.invalid", first_name:"Fixture", last_name:"Owner"},
      memberships:[{account_id:account, account_name:"Billing BFF fixture", role:"owner"}]});
    case "/control/v2/projects/?environment=production":
      response.setHeader("X-Hookstride-Project-Environment", "v1:production");
      return send(200, [{
      id, account_id:account, name:"Billing BFF fixture project", slug:"billing-bff", role:"owner",
      is_active:true, environment:"production",
    }]);
    case root + "usage/": return send(200, {allowance:usage});
    case root + "billing/usd-quote/": return usdOnly ? send(200, {settlement_currency:"GHS",auto_renew:false,
      rates_attribution_url:"https://www.exchangerate-api.com",offers:[
        {plan_code:"flex",flex_bundles:1,list_amount_minor:500,list_currency:"USD",credits_per_purchase:25000,monthly_event_quota:null},
        ...[[4,1250],[10,2450],[40,6200]].map(([n,price])=>({plan_code:"flex",flex_bundles:n,list_amount_minor:price,list_currency:"USD",credits_per_purchase:n*25000,monthly_event_quota:null})),
        {plan_code:"team",flex_bundles:1,list_amount_minor:3500,list_currency:"USD",credits_per_purchase:0,monthly_event_quota:250000},
      ]}) : send(404, {});
    case root + "billing/commercial-entitlements/": return send(200,{
      workspace_projects:{active:1,limit:1},enterprise_contract:{approved:false,valid_until:null},
      security_entitlements:{mtls:{included:false},saml_sso:{included:false}},
    });
    case root + "billing/": return send(200, {
      plan_limits:{free:{retention_days:7,polling_groups:1},flex:{retention_days:30,polling_groups:3},team:{retention_days:90,polling_groups:10}},
      plan_feature_catalog:{flex:{polling_streams:true}},
      plan_quote_verification:true, flex_max_bundles_per_checkout:4,
      ...(scenario==="missing-free" ? {} : {free_monthly_event_quota:scenario==="invalid-free" ? 0 : 50000}),
      workspace_allowance:usage,
      ...(scenario ? {commercial_plan:plan,workspace_team_change:teamChange,workspace_downgrade:downgrade} : {}),
      subscription:{plan_code:paidTeam ? "team" : activeFlex ? "flex" : "free", provider:"direct", status:"active",
        current_period_end:paidTeam ? paidEnd : null,
        flex_credits:scenario === "flex" || activeFlex ? 120 : 0, auto_renew:renewalConfigured,
        auto_renew_available:scenario ? scenario.startsWith("legacy-") : true,
        renewal_pending:scenario==="pending"},
      plans:{flex:{amount_major:59, currency:"GHS", description:"Backend-priced Flex", billing_kind:"credits",
        credits_per_purchase:25000, monthly_event_quota:null},
      team:{amount_major:173, currency:"GHS", description:"Backend-priced Team", billing_kind:"prepaid",
        credits_per_purchase:0, monthly_event_quota:250000}},
      records:[{reference:"whr_a15b700facade0000000000000000001",plan_code:"team",
        currency:"GHS",amount_minor:17300,list_currency:"USD",list_amount_minor:1699,
        status:"success",created_at:"2026-01-01T00:00:00Z"},
        {reference:"whr_a15b700facade0000000000000000002",plan_code:"flex",currency:"GHS",
         amount_minor:5900,status:"success",created_at:"2025-12-01T00:00:00Z"}],
    });
  }
  if (!usdOnly && request.method === "POST" && request.url === root + "billing/flex-checkout/") {
    let raw = "";
    for await (const part of request) {
      raw += part;
      if (raw.length > 1000) return send(400, {detail:"Fixture request too large."});
    }
    let body;
    try { body = JSON.parse(raw); } catch { return send(400, {detail:"Bad fixture JSON."}); }
    if (body.plan_code !== "flex" || body.auto_renew !== false || body.flex_bundles !== 2 ||
        body.expected_plan_amount_minor !== 11800 || body.expected_plan_currency !== "GHS" ||
        body.expected_flex_credits !== 50000 || Object.keys(body).length !== 6)
      return send(409, {detail:"Checkout must match the exact scoped quote."});
    return send(200, {authorization_url:"https://checkout.paystack.com/synthetic-billing-bff-only"});
  }
  return send(404, {detail:"Not in signed fixture project scope."});
}
