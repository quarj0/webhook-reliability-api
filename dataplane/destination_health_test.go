package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestDestinationRecoveryHealthScopeAndBound(t *testing.T) {
	_,pool:=deliveryTestDatabase(t)
	ctx,cancel:=context.WithTimeout(t.Context(),60*time.Second)
	defer cancel()
	store:=postgresStore{pool}
	owner:=seedTenant(t,ctx,pool,20)
	other:=seedTenant(t,ctx,pool,20)
	token:="whdr_"+strings.Repeat("a",64)
	digest:=sha256.Sum256([]byte(token+"\x00"+owner.project))
	if _,err:=pool.Exec(ctx,"INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)",owner.project,digest[:]);err!=nil {t.Fatal(err)}
	server:=httptest.NewServer(api{reads:store,writes:store,destinationHealthReader:store,publicProjectAPI:true}.routes())
	defer server.Close()
	request:=func(key,project,id string,status int)destinationHealthSnapshot{
		t.Helper()
		req:=httptest.NewRequest(http.MethodGet,"/api/v1/destinations/"+id+"/health/",nil)
		req.Header.Set("Authorization","Bearer "+key)
		req.Header.Set("X-Hookstride-Project",project)
		w:=httptest.NewRecorder()
		api{reads:store,writes:store,destinationHealthReader:store}.routes().ServeHTTP(w,req)
		if w.Code!=status {t.Fatalf("health HTTP %d want %d: %s",w.Code,status,w.Body.String())}
		if w.Header().Get("Cache-Control")!="no-store" {t.Fatal("health response cacheable")}
		var snapshot destinationHealthSnapshot
		if status==200 {
			if err:=json.Unmarshal(w.Body.Bytes(),&snapshot);err!=nil {t.Fatal(err)}
			if snapshot.Project!=owner.project || snapshot.Destination!=id {t.Fatal("unexpected scope")}
		}
		return snapshot
	}
	id:=owner.endpoints[0]
	initial:=request(token,owner.project,id,200)
	if initial.ObservationAgeMS==nil || initial.ServedAt.Before(initial.ObservedAt) {t.Fatalf("missing real freshness: %+v",initial)}
	if initial.CircuitState!="not_observed" || initial.QueuedCount!=0 || initial.DispatchConcurrency!=nil || initial.EarliestQueueAvailability!=nil || !initial.Active {t.Fatalf("fabricated initial health: %+v",initial)}
	request(owner.key,owner.project,id,401)
	request(token,other.project,id,401)
	request(token,owner.project,other.endpoints[0],404)
	request(token,owner.project,"invalid",400)
	seedDelivery(t,ctx,store,owner)
	seedDelivery(t,ctx,store,other)
	if _,err:=pool.Exec(ctx,`
		INSERT INTO hookstride_data.destination_circuits(project_id,destination_id,failures,open_until)
		VALUES($1::uuid,$2::uuid,5,clock_timestamp()+interval '1 hour')`,owner.project,id);err!=nil {t.Fatal(err)}
	if _,err:=pool.Exec(ctx,`
		INSERT INTO hookstride_data.destination_dispatch_limits(project_id,destination_id,concurrency,blocked_until)
		VALUES($1::uuid,$2::uuid,1,clock_timestamp()+interval '2 hours')`,owner.project,id);err!=nil {t.Fatal(err)}
	snapshot:=request(token,owner.project,id,200)
	if snapshot.CircuitState!="open" || snapshot.QueuedCount!=1 || snapshot.QueuedCountCapped || snapshot.DispatchConcurrency==nil || *snapshot.DispatchConcurrency!=1 || snapshot.DispatchBlockedUntil==nil || snapshot.EarliestQueueAvailability==nil {t.Fatalf("open snapshot: %+v",snapshot)}
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destination_circuits SET open_until=clock_timestamp()-interval '1 second' WHERE project_id=$1::uuid",owner.project);err!=nil {t.Fatal(err)}
	if snapshot=request(token,owner.project,id,200);snapshot.CircuitState!="half_open_ready" {t.Fatal("wrong expired circuit state")}
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destination_circuits SET probe_token=gen_random_uuid(),probe_until=clock_timestamp()+interval '30 seconds' WHERE project_id=$1::uuid",owner.project);err!=nil {t.Fatal(err)}
	if snapshot=request(token,owner.project,id,200);snapshot.CircuitState!="probe_in_progress" {t.Fatal("wrong probe state")}
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destinations SET active=false WHERE project_id=$1::uuid AND id=$2::uuid",owner.project,id);err!=nil {t.Fatal(err)}
	if snapshot=request(token,owner.project,id,200);snapshot.Active {t.Fatal("paused destination shown active")}
	// Synthetic large queue solely for bounded read-path testing; do not
	// use these inserts as evidence of acceptance or billing performance.
	if _,err:=pool.Exec(ctx,`
		WITH inserted AS (
		    INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload)
		    SELECT $1::uuid,$2::uuid,'fixture.health','{}'::jsonb FROM generate_series(1,$3)
		    RETURNING id,project_id,destination_id
		)
		INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
		SELECT id,project_id,destination_id FROM inserted`,owner.project,id,destinationHealthCountLimit);err!=nil {t.Fatal(err)}
	started:=time.Now()
	snapshot=request(token,owner.project,id,200)
	if snapshot.QueuedCount!=destinationHealthCountLimit || !snapshot.QueuedCountCapped {t.Fatalf("unbounded or misleading queue count: %+v",snapshot)}
	t.Logf("bounded health read for %d outstanding fixture events took %s",destinationHealthCountLimit+1,time.Since(started))
	if _,err:=pool.Exec(ctx,"DELETE FROM hookstride_data.dashboard_read_keys WHERE project_id=$1::uuid",owner.project);err!=nil {t.Fatal(err)}
	request(token,owner.project,id,401)
	resp,err:=server.Client().Get(server.URL+"/go/api/v1/destinations/"+id+"/health/")
	if err!=nil {t.Fatal(err)}
	defer resp.Body.Close()
	if resp.StatusCode!=404 {t.Fatalf("private health exposed on public route: %d",resp.StatusCode)}
}
