package main

import (
 "crypto/sha256"
 "encoding/json"
 "net/http"
 "net/http/httptest"
 "strings"
 "testing"
 "time"
)

func TestRecoveryNoticeScopeTransitionsAndRollback(t *testing.T) {
 ctx,pool:=deliveryTestDatabase(t)
 owner:=seedTenant(t,ctx,pool,20)
 foreign:=seedTenant(t,ctx,pool,20)
 store:=postgresStore{pool}
 token:="whdr_"+strings.Repeat("b",64)
 digest:=sha256.Sum256([]byte(token+"\x00"+owner.project))
 if _,err:=pool.Exec(ctx,"INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)",owner.project,digest[:]);err!=nil{t.Fatal(err)}
 for _,tenant:=range []testTenant{owner,foreign}{
  if _,err:=pool.Exec(ctx,"INSERT INTO hookstride_data.destination_circuits(project_id,destination_id,failures) VALUES($1::uuid,$2::uuid,$3)",tenant.project,tenant.endpoints[0],circuitFailureThreshold-1);err!=nil{t.Fatal(err)}
 }
 // Rollback must discard the notice AND its allocated sequence.
 code:=503
 permit:=&circuitPermit{project:owner.project,destination:owner.endpoints[0],generation:0}
 tx,err:=pool.Begin(ctx);if err!=nil{t.Fatal(err)}
 defer tx.Rollback(ctx)
 if err:=recordCircuitResult(ctx,tx,permit,deliveryResult{status:&code,outcome:"retry"});err!=nil{t.Fatal(err)}
 if err:=tx.Rollback(ctx);err!=nil{t.Fatal(err)}
 page,err:=store.recoveryNotices(ctx,digest,0)
 if err!=nil || len(page.Results)!=0 || page.HighWater!=0{t.Fatalf("rolled back notice visible: %+v %v",page,err)}
 for _,tenant:=range []testTenant{owner,foreign}{
  id:=seedDelivery(t,ctx,store,tenant)
  scope:=destinationScope{tenant.project,tenant.endpoints[0]}
  job,err:=store.claimDeliveryWithCircuit(ctx,scope,deliveryLease,true)
  if err!=nil || job==nil || job.id!=id{t.Fatalf("claim: %v",err)}
  p,err:=store.acquireCircuit(ctx,tenant.project,*job)
  if err!=nil || p==nil{t.Fatalf("permit: %v",err)}
  ok,err:=store.finishDelivery(ctx,*job,deliveryResult{status:&code,outcome:"retry",failureType:"receiver_http",retryDelay:time.Second,circuit:p})
  if err!=nil || !ok{t.Fatalf("finish: %v",err)}
  if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destination_circuits SET open_until=clock_timestamp()-interval '1 second' WHERE project_id=$1::uuid",tenant.project);err!=nil{t.Fatal(err)}
  makeDue(t,ctx,pool,id)
  job,err=store.claimDeliveryWithCircuit(ctx,scope,deliveryLease,true)
  if err!=nil || job==nil{t.Fatalf("probe claim: %v",err)}
  p,err=store.acquireCircuit(ctx,tenant.project,*job)
  if err!=nil || p==nil || p.probe==""{t.Fatalf("probe permit: %v",err)}
  status,outcome:=204,"delivered"
  if tenant.project==owner.project {status,outcome=404,"failed"}
  ok,err=store.finishDelivery(ctx,*job,deliveryResult{status:&status,outcome:outcome,circuit:p})
  if err!=nil || !ok{t.Fatalf("probe finish: %v",err)}
  // An already completed claim cannot generate another notice.
  if ok,err:=store.finishDelivery(ctx,*job,deliveryResult{status:&status,outcome:outcome,circuit:p});err!=nil || ok{t.Fatalf("stale lease changed state: %v",err)}
 }
 handler:=api{reads:store,writes:store,recoveryNoticeReader:store,publicProjectAPI:true}.routes()
 request:=func(path,key,project string,status int)recoveryNoticePage{
  t.Helper()
  req:=httptest.NewRequest(http.MethodGet,path,nil)
  req.Header.Set("Authorization","Bearer "+key)
  req.Header.Set("X-Hookstride-Project",project)
  w:=httptest.NewRecorder();handler.ServeHTTP(w,req)
  if w.Code!=status{t.Fatalf("notice HTTP %d want %d: %s",w.Code,status,w.Body.String())}
  var result recoveryNoticePage
  if status==200{
   if w.Header().Get("Cache-Control")!="no-store"{t.Fatal("cacheable private feed")}
   if err:=json.Unmarshal(w.Body.Bytes(),&result);err!=nil{t.Fatal(err)}
  }
  return result
 }
 path:="/api/v1/recovery-notices/"
 page=request(path,token,owner.project,200)
 if page.Project!=owner.project || page.HighWater!=2 || len(page.Results)!=2 ||
  page.Results[0].Sequence!=1 || page.Results[0].Kind!="circuit_opened" ||
  page.Results[1].Sequence!=2 || page.Results[1].Kind!="circuit_closed" ||
  page.Results[0].Generation==nil || *page.Results[0].Generation!=1 ||
  page.Results[1].Generation==nil || *page.Results[1].Generation!=2 ||
  page.Results[0].Destination!=owner.endpoints[0] || page.Results[1].Destination!=owner.endpoints[0]{
  t.Fatalf("unexpected scoped notices: %+v",page)
 }
 if page=request(path+"?after=1",token,owner.project,200);len(page.Results)!=1 || page.Results[0].Sequence!=2{t.Fatalf("cursor: %+v",page)}
 if page=request(path+"?after=2",token,owner.project,200);len(page.Results)!=0 || page.Results==nil{t.Fatal("empty page must be an array")}
 if _,err:=pool.Exec(ctx,"DELETE FROM hookstride_data.recovery_notices WHERE project_id=$1::uuid",owner.project);err!=nil{t.Fatal(err)}
 page=request(path,token,owner.project,200)
 if len(page.Results)!=0 || page.HighWater!=2 {t.Fatalf("expired history concealed high-water mark: %+v",page)}
 request(path+"?after=-1",token,owner.project,400)
 request(path+"?after=1&after=2",token,owner.project,400)
 request(path,owner.key,owner.project,401)
 request(path,token,foreign.project,401)
 request("/go"+path,token,owner.project,404)
 var kind string
 if err:=pool.QueryRow(ctx,"SELECT kind FROM hookstride_data.recovery_notices WHERE project_id=$1::uuid AND sequence=2",foreign.project).Scan(&kind);err!=nil || kind!="delivery_recovered"{t.Fatalf("successful probe not recorded: %s %v",kind,err)}
}

func TestRecoveryNoticeTerminalFailureOnce(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 20)
	store := postgresStore{pool}
	digest := sha256.Sum256([]byte(tenant.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", tenant.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	scope := destinationScope{tenant.project, tenant.endpoints[0]}
	id := seedDelivery(t, ctx, store, tenant)
	job, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("initial claim: %v", err)
	}
	if ok, err := store.finishDelivery(ctx, *job, deliveryResult{outcome: "retry", terminalNotice: true}); err != nil || !ok {
		t.Fatalf("retry result: %v", err)
	}
	page, err := store.recoveryNotices(ctx, digest, 0)
	if err != nil || page.HighWater != 0 {
		t.Fatalf("a retry published a terminal notice: %+v %v", page, err)
	}
	makeDue(t, ctx, pool, id)
	newJob, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || newJob == nil {
		t.Fatalf("replacement claim: %v", err)
	}
	terminalCode := 503
	result := deliveryResult{outcome: "failed", status: &terminalCode, terminalNotice: true}
	if ok, err := store.finishDelivery(ctx, *job, result); err != nil || ok {
		t.Fatalf("superseded lease recorded a terminal failure: %v", err)
	}
	if ok, err := store.finishDelivery(ctx, *newJob, result); err != nil || !ok {
		t.Fatalf("terminal result: %v", err)
	}
	page, err = store.recoveryNotices(ctx, digest, 0)
	if err != nil || page.HighWater != 1 || len(page.Results) != 1 {
		t.Fatalf("unexpected terminal notice page: %+v %v", page, err)
	}
	notice := page.Results[0]
	if notice.Kind != "terminal_failure" || notice.EventID == nil || *notice.EventID != id || notice.Generation != nil ||
		notice.HTTPStatus == nil || *notice.HTTPStatus != 503 {
		t.Fatalf("wrong terminal event identity: %+v", notice)
	}
}

func TestRecoveryNoticeIssueDoesNotReusePriorHTTPOrCrossProject(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	owner := seedTenant(t, ctx, pool, 20)
	foreign := seedTenant(t, ctx, pool, 20)
	store := postgresStore{pool}
	digest := sha256.Sum256([]byte(owner.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	scope := destinationScope{owner.project, owner.endpoints[0]}
	id := seedDelivery(t, ctx, store, owner)
	job, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("claim: %v", err)
	}
	code := 503
	if ok, err := store.finishDelivery(ctx, *job, deliveryResult{outcome: "retry", status: &code}); err != nil || !ok {
		t.Fatalf("retry: %v", err)
	}
	makeDue(t, ctx, pool, id)
	job, err = store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("claim replacement: %v", err)
	}
	if ok, err := store.finishDelivery(ctx, *job, deliveryResult{outcome: "failed", terminalNotice: true}); err != nil || !ok {
		t.Fatalf("failure: %v", err)
	}
	page, err := store.recoveryNotices(ctx, digest, 0)
	if err != nil || len(page.Results) != 1 || page.Results[0].HTTPStatus != nil {
		t.Fatalf("transport failure inherited stale HTTP: %+v %v", page, err)
	}
	foreignID := seedDelivery(t, ctx, store, foreign)
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	if err := appendDeliveryNotice(ctx, tx, owner.project, owner.endpoints[0], nil, "terminal_failure", &foreignID); err == nil {
		t.Fatal("foreign event accepted into issue receipt")
	}
}
