package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"time"
	"testing"
)

func TestBulkReplayRejectsInvalidSelectionBeforeWriting(t *testing.T) {
	handler := api{publicProjectAPI: true}.routes()
	id := "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
	for _, tc := range []struct {
		key, body string
	}{
		{"", `{"event_ids":["` + id + `"]}`},
		{"batch", `{"event_ids":[]}`},
		{"batch", `{"event_ids":["invalid"]}`},
		{"batch", `{"event_ids":["` + id + `","` + strings.ToUpper(id) + `"]}`},
		{"batch", `{"event_ids":["` + id + `"],"unknown":true}`},
		{"batch", `{"event_ids":["` + id + `"]} {}`},
	} {
		req := httptest.NewRequest(http.MethodPost, "/go/api/v1/events/bulk-replay/", strings.NewReader(tc.body))
		req.Header.Set("Authorization", "Bearer whrk_test")
		req.Header.Set("Idempotency-Key", tc.key)
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, req)
		if response.Code != http.StatusBadRequest {
			t.Fatalf("invalid selection returned %d: %s", response.Code, response.Body)
		}
	}
}

func TestDeadLettersAndBulkReplayIsolationAndAccounting(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 5)
	other := seedTenant(t, ctx, pool, 5)
	failed := []string{seedDelivery(t, ctx, store, owner), seedDelivery(t, ctx, store, owner)}
	scope := destinationScope{owner.project, owner.endpoints[0]}
	for range failed {
		job, err := store.claimDelivery(ctx, scope, deliveryLease)
		if err != nil || job == nil {
			t.Fatalf("claim failed: %v", err)
		}
		code := 404
		if ok, err := store.finishDelivery(ctx, *job, deliveryResult{
			status: &code, outcome: "failed", failureType: "receiver_http",
		}); !ok || err != nil {
			t.Fatalf("finish failed: %v", err)
		}
	}
	pending := seedDelivery(t, ctx, store, owner)
	foreign := seedDelivery(t, ctx, store, other)
	handler := api{writes: store, reads: store, publicProjectAPI: true}.routes()
	request := func(method, path, key, idem, body string) *httptest.ResponseRecorder {
		t.Helper()
		req := httptest.NewRequest(method, path, strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("Idempotency-Key", idem)
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, req)
		return response
	}

	const listPath = "/go/api/v1/events/dead-letter/"
	pageResponse := request(http.MethodGet, listPath+"?status=pending&limit=1", owner.key, "", "")
	var page eventListPage
	if pageResponse.Code != 200 || json.Unmarshal(pageResponse.Body.Bytes(), &page) != nil ||
		page.Count != 2 || page.Next == nil || !strings.Contains(*page.Next, "status=failed") {
		t.Fatalf("dead-letter list lost its terminal filter: %s", pageResponse.Body)
	}
	if response := request(http.MethodGet, listPath, other.key, "", ""); response.Code != 200 ||
		json.Unmarshal(response.Body.Bytes(), &page) != nil || page.Count != 0 {
		t.Fatalf("foreign project saw failed events: %s", response.Body)
	}

	const bulkPath = "/go/api/v1/events/bulk-replay/"
	body, _ := json.Marshal(bulkReplayRequest{EventIDs: []string{failed[0], foreign, pending, failed[1]}})
	bulk := func(key, idem string) []bulkReplayItem {
		t.Helper()
		response := request(http.MethodPost, bulkPath, key, idem, string(body))
		var result struct {
			Results []bulkReplayItem `json:"results"`
		}
		if response.Code != 200 || json.Unmarshal(response.Body.Bytes(), &result) != nil || len(result.Results) != 4 {
			t.Fatalf("unexpected bulk response: %d %s", response.Code, response.Body)
		}
		return result.Results
	}
	first := bulk(owner.key, "batch")
	if first[0].Status != 201 || first[1].Status != 404 || first[2].Status != 409 || first[3].Status != 201 {
		t.Fatalf("unexpected item outcomes: %+v", first)
	}
	again := bulk(owner.key, "batch")
	for _, i := range []int{0, 3} {
		if again[i].Status != 200 || again[i].EventID != first[i].EventID || first[i].EventID == "" {
			t.Fatalf("idempotency failed for item %d: %+v", i, again[i])
		}
	}
	// Single and bulk replay must use the same receipt and billing identity.
	for _, i := range []int{0, 3} {
		source := failed[0]
		if i == 3 {
			source = failed[1]
		}
		response := request(http.MethodPost, "/go/api/v1/events/"+source+"/replay/", owner.key, "batch", "")
		var replayed event
		if response.Code != 200 || json.Unmarshal(response.Body.Bytes(), &replayed) != nil || replayed.ID != first[i].EventID {
			t.Fatalf("single replay did not recover bulk receipt: %d %s", response.Code, response.Body)
		}
	}
	exhausted := bulk(owner.key, "another-batch")
	if exhausted[0].Status != 429 || exhausted[3].Status != 429 {
		t.Fatalf("new replay failed to enforce quota: %+v", exhausted)
	}
	if response := request(http.MethodPost, bulkPath, "whrk_invalid", "batch", string(body)); response.Code != 401 {
		t.Fatalf("invalid API key returned %d", response.Code)
	}

	var accepted, queued int
	err := pool.QueryRow(ctx, `
		SELECT (SELECT accepted FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid)
	`, owner.project).Scan(&accepted, &queued)
	if err != nil || accepted != 5 || queued != 3 {
		t.Fatalf("quota or queue mismatch: accepted=%d queued=%d err=%v", accepted, queued, err)
	}
}

func TestBulkReplayMaximumBatchConcurrentRetry(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	store:=postgresStore{pool}
	owner:=seedTenant(t,ctx,pool,2*maxBulkReplay)
	other:=seedTenant(t,ctx,pool,5)
	ids:=make([]string,maxBulkReplay)
	for i:=range ids {ids[i]=seedDelivery(t,ctx,store,owner)}
	scope:=destinationScope{owner.project,owner.endpoints[0]}
	for range ids {
		job,err:=store.claimDelivery(ctx,scope,deliveryLease)
		if err!=nil || job==nil {t.Fatalf("claim: %v",err)}
		status:=404
		if ok,err:=store.finishDelivery(ctx,*job,deliveryResult{status:&status,outcome:"failed"});err!=nil || !ok {t.Fatalf("finish: %v",err)}
	}
	body,err:=json.Marshal(bulkReplayRequest{EventIDs:ids})
	if err!=nil {t.Fatal(err)}
	handler:=api{writes:store,reads:store}.routes()
	request:=func(key,idem string)(int,[]bulkReplayItem){
		req:=httptest.NewRequest(http.MethodPost,"/api/v1/events/bulk-replay/",strings.NewReader(string(body)))
		req.Header.Set("Authorization","Bearer "+key)
		req.Header.Set("Idempotency-Key",idem)
		w:=httptest.NewRecorder()
		handler.ServeHTTP(w,req)
		var result struct{ Results []bulkReplayItem `json:"results"` }
		if err:=json.Unmarshal(w.Body.Bytes(),&result);err!=nil {t.Errorf("decode replay: %v",err)}
		return w.Code,result.Results
	}
	var status [2]int
	var results [2][]bulkReplayItem
	var group sync.WaitGroup
	started:=time.Now()
	for i:=range results {
		group.Go(func(){status[i],results[i]=request(owner.key,"max-batch")})
	}
	group.Wait()
	if status!=[2]int{200,200} || len(results[0])!=maxBulkReplay || len(results[1])!=maxBulkReplay {t.Fatalf("bulk result status=%v lengths=%d,%d",status,len(results[0]),len(results[1]))}
	unique:=map[string]bool{}
	for i,source:=range ids {
		a,b:=results[0][i],results[1][i]
		if a.SourceID!=source || b.SourceID!=source || a.EventID=="" || a.EventID!=b.EventID || unique[a.EventID] || !(a.Status==201 && b.Status==200 || a.Status==200 && b.Status==201) {t.Fatalf("replay item %d did not reconcile: %+v %+v",i,a,b)}
		unique[a.EventID]=true
	}
	if code,items:=request(other.key,"max-batch");code!=200 || len(items)!=maxBulkReplay {t.Fatalf("foreign request: %d",code)} else {
		for _,item:=range items {if item.Status!=404 || item.EventID!="" {t.Fatal("foreign replay returned owner data")}}
	}
	if code,items:=request(owner.key,"new-batch");code!=200 || len(items)!=maxBulkReplay {t.Fatalf("quota request: %d",code)} else {
		for _,item:=range items {if item.Status!=429 || item.Code!="EVENT_QUOTA_EXCEEDED" {t.Fatalf("quota escaped: %+v",item)}}
	}
	var usage,events,outbox,replays int
	err=pool.QueryRow(ctx,`
		SELECT COALESCE((SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),0),
		       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid AND scope LIKE 'replay:%')`,owner.project).Scan(&usage,&events,&outbox,&replays)
	if err!=nil || usage!=2*maxBulkReplay || events!=usage || outbox!=maxBulkReplay || replays!=maxBulkReplay {t.Fatalf("replay reconciliation usage=%d events=%d outbox=%d receipts=%d err=%v",usage,events,outbox,replays,err)}
	t.Logf("reconciled %d overlapping replay operations, %d unique replays, elapsed=%s",2*maxBulkReplay,maxBulkReplay,time.Since(started))
}
