// Synthetic R3 task 01 request/period oracle; no runtime or network dependencies.
// Run: node docs/release3/request_ledger_dry_run.mjs
function verifyRequestLedger(expected, observations, totals) {
  const assert = (ok,msg) => { if (!ok) throw new Error(msg); };
  const key = (...parts) => JSON.stringify(parts);
  const uniqueMap = (rows, fn) => {
    const map = new Map();
    for (const row of rows) {
      const k=fn(row);
      assert(!map.has(k),"duplicate observation: "+k);
      map.set(k,row);
    }
    return map;
  };
  const requests=uniqueMap(expected, r=>r.request);
  const actual=uniqueMap(observations,r=>r.request);
  const accepted=new Map(), receipts=new Map(), periods=new Map(), grants=new Map();
  const children=new Set();
  const add=(map,k,amount)=>map.set(k,(map.get(k)||0)+amount);
  let issued=0,unsent=0,newCount=0,duplicates=0,rejected=0,uncertain=0;
  assert(requests.size===actual.size,"request count drift");
  for (const e of expected) {
    const a=actual.get(e.request);
    assert(a && a.workspace===e.workspace && a.project===e.project,"scope or request drift");
    assert(a.status===e.status && a.resolution===e.resolution,"request result or resolution drift");
    assert(Array.isArray(a.children) && JSON.stringify([...a.children].sort())===JSON.stringify([...e.children].sort()),"child set drift");
    assert(a.receipt===e.receipt,"receipt drift");
    if(e.status==="unsent") {unsent++;continue;}
    issued++;
    if(e.status==="uncertain") {
      uncertain++;
      assert(["committed","not_committed"].includes(e.resolution),"unresolved request");
      assert(e.receipt!==null,"uncertain keyless operation cannot be resolved by receipt");
    } else assert(e.resolution===null,"unexpected resolution");
    const isNew=e.status==="new" || (e.status==="uncertain" && e.resolution==="committed");
    if(isNew) {
      if(e.status==="new")newCount++;
      assert(e.children.length>0 || e.kind==="incoming","missing outbound event");
      assert(e.kind!=="manual_replay" || e.children.length===1,"invalid manual replay");
      assert(["incoming","outbound","manual_replay"].includes(e.kind),"invalid operation kind");
      assert(e.kind!=="manual_replay" || (e.source && e.children[0]!==e.source),"replay must create distinct child");
      assert(a.source===e.source,"replay lineage drift");
      const units=e.kind==="incoming"?1:e.children.length;
      assert(a.units===units,"new acceptance unit drift");
      for(const id of e.children) {
        assert(!children.has(id),"duplicate accepted child");
        children.add(id);
      }
      accepted.set(e.request,e);
      if(e.receipt!==null) {
        const rk=key(e.workspace,e.project,e.receipt);
        assert(!receipts.has(rk),"duplicate new receipt");
        receipts.set(rk,e);
      }
      add(periods,key(e.workspace,e.project,e.period),units);
      if(e.grant!==null)add(grants,key(e.workspace,e.grant),units);
    } else {
      assert(a.units===0,"non-new request charged");
      if(e.status==="duplicate") duplicates++;
      else if(e.status==="rejected") rejected++;
      else assert(e.status==="uncertain" && e.resolution==="not_committed","invalid request state");
    }
  }
  for(const e of expected) {
    if(e.status==="duplicate") {
      const prior=receipts.get(key(e.workspace,e.project,e.receipt));
      assert(prior && JSON.stringify([...prior.children].sort())===JSON.stringify([...e.children].sort()),"duplicate receipt does not match original");
    } else if(["unsent","rejected"].includes(e.status) || e.resolution==="not_committed") {
      const a=actual.get(e.request);
      assert(a.units===0 && !a.children.length,"non-acceptance produced work");
      if(e.resolution==="not_committed")assert(!receipts.has(key(e.workspace,e.project,e.receipt)),"uncommitted receipt exists");
    }
  }
  const compareTotals=(rows,map,fn,label)=>{
    const m=uniqueMap(rows,fn);
    assert(m.size===map.size && [...map].every(([k,v])=>m.get(k)?.units===v),label+" drift");
  };
  compareTotals(totals.periods,periods,r=>key(r.workspace,r.project,r.period),"period usage");
  compareTotals(totals.grants,grants,r=>key(r.workspace,r.grant),"grant consumption");
  assert(expected.length===issued+unsent && issued===newCount+duplicates+rejected+uncertain,"load accounting drift");
  return {offered:expected.length,issued,unsent,newResponses:newCount,duplicates,rejected,uncertain,resolvedNew:accepted.size,children:children.size,units:[...periods.values()].reduce((a,b)=>a+b,0)};
}

function requestFixtureDryRun() {
  const w="workspace-a",p="project-a";
  const base={workspace:w,project:p,source:null,resolution:null,kind:"outbound",period:"nov",grant:"g-old"};
  const expected=[
    {...base,request:"1",status:"new",receipt:"r1",children:["a"]},
    {...base,request:"2",status:"duplicate",receipt:"r1",children:["a"]},
    {...base,request:"3",status:"new",receipt:null,children:["b"]},
    {...base,request:"4",status:"uncertain",resolution:"committed",receipt:"r2",children:["c","d"]},
    {...base,request:"5",status:"uncertain",resolution:"not_committed",receipt:"r3",children:[]},
    {...base,request:"6",status:"rejected",receipt:"r4",children:[]},
    {...base,request:"7",status:"unsent",receipt:null,children:[]},
    {...base,request:"8",status:"new",kind:"incoming",receipt:"r5",children:[],period:"dec",grant:"g-new"},
    {...base,request:"9",status:"new",kind:"manual_replay",receipt:"r6",children:["e"],source:"a",period:"dec",grant:"g-new"}
  ];
  // Independent synthetic observed request records and deltas.
  const a=(request,status,receipt,children,units,resolution=null,source=null)=>({request,status,receipt,children,units,resolution,source,workspace:w,project:p});
  const observed=[
    a("1","new","r1",["a"],1),a("2","duplicate","r1",["a"],0),
    a("3","new",null,["b"],1),a("4","uncertain","r2",["c","d"],2,"committed"),
    a("5","uncertain","r3",[],0,"not_committed"),a("6","rejected","r4",[],0),
    a("7","unsent",null,[],0),a("8","new","r5",[],1),
    a("9","new","r6",["e"],1,null,"a")
  ];
  const totals={periods:[{workspace:w,project:p,period:"nov",units:4},{workspace:w,project:p,period:"dec",units:2}],grants:[{workspace:w,grant:"g-old",units:4},{workspace:w,grant:"g-new",units:2}]};
  const result=verifyRequestLedger(expected,observed,totals);
  if(result.units!==6 || result.resolvedNew!==5 || result.children!==5)throw Error("golden totals");
  const mutations=[
    (o,t)=>o.pop(),(o,t)=>o.push({...o[0]}),(o,t)=>o[1].units=1,
    (o,t)=>o[2].receipt="invented",(o,t)=>o[3].resolution=null,
    (o,t)=>o[4].units=1,(o,t)=>o[5].children=["bad"],
    (o,t)=>o[6].units=1,(o,t)=>o[8].source="b",
    // Explicitly prove that zero-route incoming acceptance still costs one unit,
    // while producing no delivery child; replay must create a distinct child.
    (o,t)=>o[7].units=0,(o,t)=>o[7].children=["unexpected"],
    (o,t)=>o[8].children=["a"],(o,t)=>o[8].units=0,
    (o,t)=>{t.periods[0].units--;t.periods[1].units++;},
    (o,t)=>{t.grants[0].units--;t.grants[1].units++;},
    (o,t)=>o[0].workspace="other"
  ];
  for(const mutate of mutations) {
    const o=JSON.parse(JSON.stringify(observed)),t=JSON.parse(JSON.stringify(totals));
    mutate(o,t);
    let failed=false;
    try{verifyRequestLedger(expected,o,t);}catch{failed=true;}
    if(!failed)throw Error("missed injected drift");
  }
  return {...result,corruptionsRejected:mutations.length};
}

console.log(JSON.stringify(requestFixtureDryRun(), null, 2));
