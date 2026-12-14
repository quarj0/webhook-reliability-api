// Release 3 tasks 00/01: standalone synthetic design fixture; no runtime or network dependencies.
// Run: node docs/release3/contract_dry_run.mjs
function policyFixtureValid(p) {
  const exact = (o, keys) => o && typeof o === "object" && !Array.isArray(o) && Object.keys(o).sort().join(",") === keys.slice().sort().join(",");
  const integer = (v, min, max) => Number.isSafeInteger(v) && v >= min && v <= max;
  if (!exact(p, ["version","concurrency","rate","retry"]) || p.version !== 1) return false;
  const c=p.concurrency, r=p.rate, t=p.retry;
  if (!exact(c,["mode","max"]) || !["fixed","adaptive"].includes(c.mode) || !integer(c.max,1,8)) return false;
  // These are structural test bounds, not approved customer entitlements.
  if (!exact(r,["requests","period_seconds","burst"]) || !integer(r.requests,1,Number.MAX_SAFE_INTEGER) || ![1,60].includes(r.period_seconds) || !integer(r.burst,1,Number.MAX_SAFE_INTEGER)) return false;
  if (t && ["standard","extended"].includes(t.mode)) return exact(t,["mode"]);
  if (!exact(t,["mode","delays_seconds","max_attempts","max_age_seconds"]) || t.mode !== "custom" || !Array.isArray(t.delays_seconds)) return false;
  const d=t.delays_seconds;
  return integer(d.length,1,31) && d.every((v,i)=>integer(v,1,86400) && (i===0 || v>=d[i-1])) && t.max_attempts===d.length+1 && integer(t.max_age_seconds,1,604800) && d.reduce((a,b)=>a+b,0)<=t.max_age_seconds;
}

function reconcile(expected, observed) {
  const fail = message => { throw Error(message); };
  const canon = values => JSON.stringify([...values].sort());
  const scope = row => JSON.stringify([row.workspace,row.project]);
  const grantScope = row => JSON.stringify([row.workspace,row.grant]);
  const eventKey = row => JSON.stringify([row.workspace,row.project,row.id]);
  const receiptKey = row => JSON.stringify([row.workspace,row.project,row.receipt]);
  const mapAdd = (map,k,n) => map.set(k,(map.get(k)||0)+n);
  const counts = (rows,key) => {
    const m=new Map();
    for (const row of rows) {
      const k=key(row);
      if (m.has(k) || !Number.isSafeInteger(row.units) || row.units<0) fail("invalid or duplicate usage row");
      m.set(k,row.units);
    }
    return m;
  };
  const eqMap = (a,b,label) => {
    if (a.size!==b.size || [...a].some(([k,v])=>b.get(k)!==v)) fail(label+" mismatch");
  };
  const wantedEvents=new Map(), wantedReceipts=new Map(), usage=new Map(), grants=new Map();
  const ops=new Set();
  for (const row of expected) {
    const operation=JSON.stringify([row.workspace,row.project,row.operation]);
    if (ops.has(operation)) fail("duplicate expected operation");
    ops.add(operation);
    const children=row.children;
    let units=0;
    if (row.kind==="outbound") units=children.length;
    else if (row.kind==="incoming") units=1;
    else if (row.kind==="manual_replay") {
      if (children.length!==1) fail("manual replay must create one child");
      units=1;
    } else fail("unexpected operation kind");
    const rk=receiptKey(row);
    if (wantedReceipts.has(rk)) fail("duplicate expected receipt");
    wantedReceipts.set(rk,canon(children));
    mapAdd(usage,scope(row),units);
    if (row.grant!==null) mapAdd(grants,grantScope(row),units);
    for (const id of children) {
      const k=eventKey({...row,id});
      if (wantedEvents.has(k)) fail("duplicate expected child");
      wantedEvents.set(k,row.receipt);
    }
  }
  const actualEvents=new Map();
  for (const row of observed.children) {
    const k=eventKey(row);
    if (actualEvents.has(k)) fail("duplicate child across states");
    if (!["pending","leased","delivered","terminal_failed"].includes(row.state)) fail("unknown child state");
    actualEvents.set(k,row.receipt);
  }
  eqMap(wantedEvents,actualEvents,"accepted child/state");
  const actualReceipts=new Map();
  for (const row of observed.receipts) {
    const k=receiptKey(row);
    if (actualReceipts.has(k)) fail("duplicate durable receipt");
    actualReceipts.set(k,canon(row.children));
  }
  eqMap(wantedReceipts,actualReceipts,"receipt/route set");
  eqMap(usage,counts(observed.usage,scope),"project usage");
  eqMap(grants,counts(observed.grants,grantScope),"grant consumption");
  return {operations:ops.size,children:wantedEvents.size,units:[...usage.values()].reduce((a,b)=>a+b,0)};
}

function dryRun() {
  const fixture={version:1,concurrency:{mode:"adaptive",max:4},rate:{requests:60,period_seconds:60,burst:3},retry:{mode:"custom",delays_seconds:[30,120,600],max_attempts:4,max_age_seconds:3600}};
  const copy=v=>JSON.parse(JSON.stringify(v));
  const check=(v,m)=>{if(!v)throw Error(m);};
  check(policyFixtureValid(fixture),"valid example rejected");
  const invalid=[
    p=>p.concurrency.max=9,p=>p.rate.requests=0,p=>p.rate.period_seconds=5,p=>p.retry.delays_seconds=[120,30,600],
    p=>p.retry.max_attempts=3,p=>p.retry.max_age_seconds=60,p=>p.retry.extra=true,p=>p.rate.burst=1.5,p=>p.version=2
  ];
  for(const mutate of invalid){const p=copy(fixture);mutate(p);check(!policyFixtureValid(p),"invalid policy accepted");}
  const expected=[
    {workspace:"w1",project:"p1",grant:"g1",operation:"out1",receipt:"r1",kind:"outbound",children:["a","b"]},
    {workspace:"w1",project:"p1",grant:"g1",operation:"in0",receipt:"r2",kind:"incoming",children:[]},
    {workspace:"w1",project:"p2",grant:"g1",operation:"in1",receipt:"r3",kind:"incoming",children:["c","d"]},
    {workspace:"w1",project:"p2",grant:"g1",operation:"replay1",receipt:"r4",kind:"manual_replay",children:["e"]},
    {workspace:"w2",project:"p3",grant:null,operation:"out2",receipt:"r5",kind:"outbound",children:["f"]}
  ];
  // Observations are written independently, not synthesized from expected.
  // Retries and same-ID recovery do not create new children or charges.
  const observed={
    receipts:[
      {workspace:"w1",project:"p1",receipt:"r1",children:["b","a"]},
      {workspace:"w1",project:"p1",receipt:"r2",children:[]},
      {workspace:"w1",project:"p2",receipt:"r3",children:["c","d"]},
      {workspace:"w1",project:"p2",receipt:"r4",children:["e"]},
      {workspace:"w2",project:"p3",receipt:"r5",children:["f"]}
    ],
    children:[
      {workspace:"w1",project:"p1",receipt:"r1",id:"a",state:"delivered"},
      {workspace:"w1",project:"p1",receipt:"r1",id:"b",state:"leased"},
      {workspace:"w1",project:"p2",receipt:"r3",id:"c",state:"pending"},
      {workspace:"w1",project:"p2",receipt:"r3",id:"d",state:"terminal_failed"},
      {workspace:"w1",project:"p2",receipt:"r4",id:"e",state:"delivered"},
      {workspace:"w2",project:"p3",receipt:"r5",id:"f",state:"pending"}
    ],
    usage:[{workspace:"w1",project:"p1",units:3},{workspace:"w1",project:"p2",units:2},{workspace:"w2",project:"p3",units:1}],
    grants:[{workspace:"w1",grant:"g1",units:5}]
  };
  const result=reconcile(expected,observed);
  check(result.units===6 && result.children===6 && result.operations===5,"unexpected golden totals");
  const corruptions=[
    ["missing child",o=>o.children.pop()],
    ["duplicate state",o=>o.children.push({...o.children[0],state:"pending"})],
    ["extra charge",o=>o.usage[0].units++],
    ["grant drift",o=>o.grants[0].units++],
    ["wrong tenant",o=>o.children[0].workspace="w2"],
    ["wrong receipt",o=>o.children[0].receipt="r2"],
    ["missing zero-route receipt",o=>o.receipts.splice(1,1)],
    ["wrong fanout",o=>o.receipts[0].children=["a"]],
    ["duplicate receipt",o=>o.receipts.push(o.receipts[0])]
  ];
  for(const [name,mutate] of corruptions){
    const o=copy(observed);mutate(o);let rejected=false;
    try{reconcile(expected,o);}catch{rejected=true;}
    check(rejected,"oracle missed "+name);
  }
  return {...result,invalidPoliciesRejected:invalid.length,ledgerCorruptionsRejected:corruptions.length};
}

console.log(JSON.stringify(dryRun(), null, 2));
