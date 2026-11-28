package main

import (
	"context"
	"encoding/json"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestProjectTokenBucketSharedBurstAndRefill(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	s := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	other := seedTenant(t, ctx, pool, 20)
	const spacing = time.Minute
	const burst = 4
	var group sync.WaitGroup
	var accepted atomic.Int32
	for range 16 {
		group.Go(func() {
			ok, err := s.takeProjectToken(ctx, tenant.project, spacing, burst)
			if err != nil {
				t.Error(err)
			}
			if ok {
				accepted.Add(1)
			}
		})
	}
	group.Wait()
	if accepted.Load() != burst {
		t.Fatalf("shared bucket accepted %d, want %d", accepted.Load(), burst)
	}
	if ok, err := s.takeProjectToken(ctx, other.project, spacing, burst); err != nil || !ok {
		t.Fatalf("separate project blocked: %v", err)
	}
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.project_request_buckets
		SET next_at=statement_timestamp()+interval '2 minutes 30 seconds'
		WHERE project_id=$1::uuid`, tenant.project); err != nil {
		t.Fatal(err)
	}
	if ok, err := s.takeProjectToken(ctx, tenant.project, spacing, burst); err != nil || !ok {
		t.Fatalf("refilled token denied: %v", err)
	}
	if ok, err := s.takeProjectToken(ctx, tenant.project, spacing, burst); err != nil || ok {
		t.Fatalf("extra token admitted: %v", err)
	}
	if ok, err := s.takeProjectToken(ctx, tenant.project, 0, burst); err == nil || ok {
		t.Fatal("invalid spacing accepted")
	}
}

func TestFairWriterThreeProjectsNoStarvation(t *testing.T) {
	f := &fairWriter{capacity: 1, maxWaiting: 16}
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	hold := f.acquire(ctx, "a")
	if hold == nil {
		t.Fatal("initial slot unavailable")
	}
	defer hold()
	order := make(chan string, 7)
	var group sync.WaitGroup
	for i, project := range []string{"a", "a", "a", "b", "b", "b", "c"} {
		group.Go(func() {
			release := f.acquire(ctx, project)
			if release == nil {
				order <- "cancelled"
				return
			}
			order <- project
			release()
		})
		for {
			f.mu.Lock()
			n := len(f.waiting)
			f.mu.Unlock()
			if n == i+1 {
				break
			}
			select {
			case <-ctx.Done():
				t.Fatal("failed to queue fixture")
			case <-time.After(time.Millisecond):
			}
		}
	}
	hold()
	group.Wait()
	for _, want := range []string{"b", "c", "a", "b", "a", "b", "a"} {
		select {
		case got := <-order:
			if got != want {
				t.Fatalf("got %s want %s", got, want)
			}
		default:
			t.Fatal("missing admission")
		}
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.active != 0 || len(f.projects) != 0 || len(f.waiting) != 0 {
		t.Fatal("scheduler leaked inactive project state")
	}
}

func TestDestinationCircuitRejectsExpiredAndSupersededLease(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	s := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 5)
	scope := destinationScope{tenant.project, tenant.endpoints[0]}
	id := seedDelivery(t, ctx, s, tenant)
	job, err := s.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("claim: %v", err)
	}
	makeDue(t, ctx, pool, id)
	if permit, err := s.acquireCircuit(ctx, tenant.project, *job); err != nil || permit != nil {
		t.Fatalf("expired job acquired circuit: %v", err)
	}
	replacement, err := s.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || replacement == nil || replacement.lease == job.lease {
		t.Fatalf("lease recovery: %v", err)
	}
	if permit, err := s.acquireCircuit(ctx, tenant.project, *job); err != nil || permit != nil {
		t.Fatalf("superseded worker acquired circuit: %v", err)
	}
	if permit, err := s.acquireCircuit(ctx, tenant.project, *replacement); err != nil || permit == nil {
		t.Fatalf("valid replacement blocked: %v", err)
	}
}

func TestInboundConditionsExtendedOperatorsAndNestedProjection(t *testing.T) {
	var data map[string]json.RawMessage
	if err := json.Unmarshal([]byte(`{"data":{"state":"paid","ref":"order-123","null":null},"secret":"omit"}`), &data); err != nil {
		t.Fatal(err)
	}
	prefix, different := "order-", "unpaid"
	conditions := []routeCondition{
		{Path: []string{"data","ref"}, Operator:"prefix", Value:&prefix},
		{Path: []string{"data","state"}, Operator:"not_equals", Value:&different},
		{Path: []string{"data","missing"}, Operator:"not_exists"},
	}
	if !routeConditionsMatch(data, conditions) {
		t.Fatal("valid conditions did not match")
	}
	for _, path := range [][]string{{"data","missing"},{"data","null"}} {
		if routeConditionsMatch(data, []routeCondition{{Path:path, Operator:"not_equals", Value:&different}}) {
			t.Fatal("missing or null coerced into a string")
		}
	}
	if routeConditionsMatch(data, []routeCondition{{Path:[]string{"data","null"}, Operator:"not_exists"}}) {
		t.Fatal("explicit null treated as absent")
	}
	id := "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
	fields := []payloadField{{Path:[]string{"data","ref"},To:"reference"},{Path:[]string{"data","null"},To:"optional"}}
	source := inboundSource{Routes:[]inboundRoute{{Pattern:"*",Destination:id}},Transforms:map[string][]payloadField{id:fields}}
	if !validInboundTransforms(source) {
		t.Fatal("nested projection rejected")
	}
	body, err := projectInboundPayload(data, fields)
	if err != nil || string(body) != `{"optional":null,"reference":"order-123"}` {
		t.Fatalf("nested projection: %s %v",body,err)
	}
	source.Transforms[id] = append(fields,payloadField{From:"data",Path:[]string{"data","state"},To:"ambiguous"})
	if validInboundTransforms(source) {
		t.Fatal("ambiguous source path accepted")
	}
}

func TestDestinationCircuitAdaptiveRecovery(t *testing.T) {
	ctx,pool := deliveryTestDatabase(t)
	s := postgresStore{pool}
	tenant := seedTenant(t,ctx,pool,20)
	scope := destinationScope{tenant.project,tenant.endpoints[0]}
	if _,err := pool.Exec(ctx,`
		INSERT INTO hookstride_data.destination_circuits(project_id,destination_id,failures,open_until)
		VALUES($1::uuid,$2::uuid,5,clock_timestamp()-interval '1 second')`,scope.project,scope.destination); err != nil {
		t.Fatal(err)
	}
	for i,want := range []int{60,120,240} {
		seedDelivery(t,ctx,s,tenant)
		job,err := s.claimDelivery(ctx,scope,deliveryLease)
		if err != nil || job == nil {t.Fatalf("claim: %v",err)}
		permit,err := s.acquireCircuit(ctx,tenant.project,*job)
		if err != nil || permit == nil || permit.probe == "" {t.Fatalf("probe: %v",err)}
		status:=503
		if ok,err := s.finishDelivery(ctx,*job,deliveryResult{status:&status,outcome:"failed",circuit:permit}); err != nil || !ok {t.Fatalf("finish: %v",err)}
		var failures,remaining int
		err=pool.QueryRow(ctx,`
			SELECT recovery_failures, floor(extract(epoch FROM open_until-clock_timestamp()))::int
			FROM hookstride_data.destination_circuits WHERE project_id=$1::uuid AND destination_id=$2::uuid`,scope.project,scope.destination).Scan(&failures,&remaining)
		if err != nil || failures != i+1 || remaining < want-2 || remaining > want {t.Fatalf("probe %d cooldown=%d count=%d err=%v",i,remaining,failures,err)}
		if _,err := pool.Exec(ctx,"UPDATE hookstride_data.destination_circuits SET open_until=clock_timestamp()-interval '1 second' WHERE project_id=$1::uuid",tenant.project);err != nil {t.Fatal(err)}
	}
}
