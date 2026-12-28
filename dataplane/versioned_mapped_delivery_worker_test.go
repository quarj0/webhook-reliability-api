package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// The isolated paid runtime fixture supplies a source-sealed mapped delivery
// contract on a distinct destination; the normal restricted writer and
// worker are used, not a fabricated debit or a pure rendering assertion.
func TestActualVersionedMappedDeliveryWorkerFixture(t *testing.T) {
	writerDSN:=os.Getenv("HOOKSTRIDE_TRANSFORM_WRITER_DSN")
	workerDSN:=os.Getenv("HOOKSTRIDE_TRANSFORM_WORKER_DSN")
	adminDSN:=os.Getenv("HOOKSTRIDE_TRANSFORM_ADMIN_DSN")
	if writerDSN=="" || workerDSN=="" || adminDSN=="" {
		t.Skip("disposable versioned mapped delivery fixture required")
	}
	ctx,cancel:=context.WithTimeout(context.Background(),25*time.Second)
	defer cancel()
	writerCfg,err:=pgxpool.ParseConfig(writerDSN)
	if err!=nil || writerCfg.ConnConfig.Host!="127.0.0.1" ||
		writerCfg.ConnConfig.Database!="test_hookstride_source_test" ||
		writerCfg.ConnConfig.User!="event_plan_outbound_fixture" ||
		os.Getenv("RUNNER_ENVIRONMENT")!="github-hosted" {
		t.Fatal("isolated transform writer unavailable")
	}
	workerCfg,err:=pgxpool.ParseConfig(workerDSN)
	if err!=nil || workerCfg.ConnConfig.Host!=writerCfg.ConnConfig.Host ||
		workerCfg.ConnConfig.Port!=writerCfg.ConnConfig.Port ||
		workerCfg.ConnConfig.Database!=writerCfg.ConnConfig.Database ||
		workerCfg.ConnConfig.User!="custom_dispatch_fixture_worker" {
		t.Fatal("isolated transform worker unavailable")
	}
	adminCfg,err:=pgxpool.ParseConfig(adminDSN)
	if err!=nil || adminCfg.ConnConfig.Host!=writerCfg.ConnConfig.Host ||
		adminCfg.ConnConfig.Port!=writerCfg.ConnConfig.Port ||
		adminCfg.ConnConfig.Database!=writerCfg.ConnConfig.Database {
		t.Fatal("isolated transform owner unavailable")
	}
	writer,err:=pgxpool.NewWithConfig(ctx,writerCfg)
	if err!=nil { t.Fatal("isolated writer connection unavailable") }
	defer writer.Close()
	admin,err:=pgxpool.NewWithConfig(ctx,adminCfg)
	if err!=nil { t.Fatal("isolated owner connection unavailable") }
	defer admin.Close()
	workerPool:=newRuntimePool(ctx,workerCfg,2,"1")
	defer workerPool.Close()
	scope:=destinationScope{project:os.Getenv("HOOKSTRIDE_TRANSFORM_PROJECT"),destination:os.Getenv("HOOKSTRIDE_TRANSFORM_DESTINATION")}
	workspace:=os.Getenv("HOOKSTRIDE_TRANSFORM_WORKSPACE")
	if !uuidPattern.MatchString(scope.project) || !uuidPattern.MatchString(scope.destination) || !uuidPattern.MatchString(workspace) {
		t.Fatal("exact synthetic transform scope required")
	}
	counter:=func() int64 {
		t.Helper()
		var value int64
		if err:=admin.QueryRow(ctx,"SELECT consumed FROM hookstride_data.custom_period_grants WHERE workspace_id=$1::uuid",workspace).Scan(&value);err!=nil {
			t.Fatal("isolated current period counter unavailable")
		}
		return value
	}
	before:=counter()
	intake:=httptest.NewTLSServer((api{writes:eventPlanOutboundStore{postgresStore{db:writer}},publicV2API:true}).routes())
	defer intake.Close()
	prefix:=`{"n":1,"unmapped":"private-fixture-value","padding":`
	payload:=prefix+strings.Repeat(" ",65537-len(prefix)-2)+"0}"
	input:=fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture.transform","payload":%s}`,scope.destination,payload)
	send:=func(want int) string {
		t.Helper()
		req,err:=http.NewRequestWithContext(ctx,http.MethodPost,intake.URL+"/api/v2/events/",strings.NewReader(input))
		if err!=nil { t.Fatal("synthetic acceptance request unavailable") }
		req.Header.Set("Authorization","Bearer whrk_synthetic_event_plan_write")
		req.Header.Set("Content-Type","application/json")
		req.Header.Set("Idempotency-Key","actual-mapped-transform")
		response,err:=intake.Client().Do(req)
		if err!=nil { t.Fatal("isolated intake HTTPS failed") }
		defer response.Body.Close()
		var receipt event
		if response.StatusCode!=want || json.NewDecoder(io.LimitReader(response.Body,1<<16)).Decode(&receipt)!=nil ||
			!uuidPattern.MatchString(receipt.ID) {
			t.Fatalf("invalid isolated acceptance receipt status %d",response.StatusCode)
		}
		return receipt.ID
	}
	id:=send(201)
	if send(200)!=id || counter()!=before+2 { t.Fatal("raw 65,537-byte acceptance did not debit exactly once") }
	var rawBytes,units int
	if err:=admin.QueryRow(ctx,"SELECT raw_bytes,charged_units FROM hookstride_data.custom_funded_events WHERE event_id=$1::uuid",id).Scan(&rawBytes,&units);err!=nil || rawBytes!=65537 || units!=2 {
		t.Fatal("raw acceptance measurement not preserved")
	}
	type observation struct{ body string; signatureOK bool }
	wire:=make(chan observation,1)
	const signingSecret="synthetic-versioned-mapped-signing"
	receiver:=httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		body,err:=io.ReadAll(io.LimitReader(r.Body,1025))
		mac:=hmac.New(sha256.New,[]byte(signingSecret))
		mac.Write([]byte(r.Header.Get("X-Webhook-Timestamp")+"."))
		mac.Write(body)
		wire<-observation{string(body),err==nil && r.Header.Get("X-Webhook-Id")==id &&
			r.Header.Get("X-Webhook-Signature")=="v1="+hex.EncodeToString(mac.Sum(nil))}
		w.WriteHeader(http.StatusOK)
	}))
	defer receiver.Close()
	resolver,err:=newProjectDeliveryResolver(scope.project,[]byte(strings.Repeat("d",32)))
	if err!=nil { t.Fatal("actual encrypted target resolver unavailable") }
	store:=postgresStore{workerPool}
	capability,err:=store.customDispatchCapability(ctx)
	if err!=nil || !capability { t.Fatal("current restricted Custom worker authority unavailable") }
	worker:=deliveryWorker{store:store,target:deliveryTarget{scope:destinationScope{project:scope.project}},
		resolveTarget:func(job deliveryJob)(deliveryTarget,error){
			target,err:=resolver(job)
			if err!=nil { return deliveryTarget{},err }
			if target.scope!=scope || target.url!="https://example.com/versioned-mapped-delivery" ||
				target.payloadContract==nil || target.payloadContract.Format!="mapped" {
				return deliveryTarget{},fmt.Errorf("actual source-sealed mapped contract differs")
			}
			// Only synthetic network address substitution. Actual decrypted
			// mapping, auth/signing, claim, rate and worker remain unchanged.
			target.url=receiver.URL
			return target,nil
		},client:receiver.Client(),commissioned:true,customRate:capability}
	// The actual commissioned worker owns the entire project (not a fixed
	// unmanaged destination). Order this freshly accepted fixture event ahead
	// of other already-funded synthetic jobs without changing their leases.
	if _,err:=admin.Exec(ctx,`UPDATE hookstride_data.delivery_outbox
		SET available_at=LEAST(clock_timestamp(),COALESCE(
			(SELECT min(available_at)-interval '1 second' FROM hookstride_data.delivery_outbox
			 WHERE scope_project=$1::uuid AND event_id<>$2::uuid),clock_timestamp()))
		WHERE scope_project=$1::uuid AND event_id=$2::uuid AND lease_token IS NULL`,scope.project,id);err!=nil {
		t.Fatal("isolated mapped fixture queue ordering failed")
	}
	time.Sleep(1100*time.Millisecond) // let the prior actual workspace rate window elapse
	worked,err:=worker.runOne(ctx)
	if err!=nil { t.Fatal("actual scoped mapped worker returned an error") }; if !worked { t.Fatal("actual scoped mapped worker had no due job") }
	select {
	case observed:=<-wire:
		var mapped map[string]any
		if !observed.signatureOK || json.Unmarshal([]byte(observed.body),&mapped)!=nil || len(mapped)!=3 ||
			mapped["value"]!=float64(1) || mapped["kind"]!="fixture.transform" || mapped["marker"]!="mapped" ||
			strings.Contains(observed.body,"private-fixture-value") || len(observed.body)>1024 {
			t.Fatal("actual mapped receiver payload or signature differs")
		}
	default: t.Fatal("funded mapped worker did not reach synthetic HTTPS receiver")
	}
	var delivered bool
	if err:=admin.QueryRow(ctx,"SELECT status='delivered' FROM hookstride_data.events WHERE id=$1::uuid",id).Scan(&delivered);err!=nil || !delivered || counter()!=before+2 {
		t.Fatal("worker transformation/retry altered paid admission counter")
	}
}
