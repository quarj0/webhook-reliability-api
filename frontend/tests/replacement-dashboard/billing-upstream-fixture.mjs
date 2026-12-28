// Synthetic signed browser -> real BFF -> loopback TLS control fixture only.
// Never invokes a payment service or accepts an actual credential.
export async function billingFixture(request, response) {
  const usdOnly = request.headers.authorization === "Bearer whrctl_billing_usd_owner_fixture_only";
  if (!usdOnly && request.headers.authorization !== "Bearer whrctl_billing_owner_fixture_only") return false;
  const account = "22222222-2222-2222-2222-222222222222";
  const id = "11111111-1111-1111-1111-111111111111";
  const root = "/control/v2/projects/" + id + "/";
  const usage = {
    allowance_type:"monthly", allowance_window:"calendar_month", effective_plan:"free",
    event_quota:50000, events_remaining:50000, workspace_monthly_events:0, flex_credits_remaining:null,
    workspace_events_accepted:0, workspace_go_events_reconciled:0, workspace_go_events_reserved:1000,
  };
  function send(status, value) {
    response.statusCode = status;
    response.end(JSON.stringify(value));
    return true;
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
    case "/control/v2/projects/?environment=hookstride_invalid_environment": return send(400, {environment:["Invalid environment"]});
    case "/control/v2/projects/?environment=production": return send(200, [{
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
      plan_quote_verification:true, flex_max_bundles_per_checkout:4, free_monthly_event_quota:50000, workspace_allowance:usage,
      subscription:{plan_code:"free", provider:"direct", status:"active", current_period_end:null,
        flex_credits:0, auto_renew:false, auto_renew_available:true},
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
