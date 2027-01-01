package main

import (
	"crypto/aes"
	"crypto/cipher"
	"testing"
	"time"
)

func TestDestinationPacing(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	s := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 50)
	scope := destinationScope{tenant.project, tenant.endpoints[0]}
	seedDelivery(t, ctx, s, tenant)
	job, err := s.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("claim: %v", err)
	}
	results := make(chan bool, 6)
	for range 6 {
		go func() {
			wait, err := s.paceDestination(ctx, scope, *job, 1)
			if err != nil {
				t.Error(err)
			}
			results <- wait == 0
		}()
	}
	allowed := 0
	for range 6 {
		if <-results {
			allowed++
		}
	}
	if allowed != 1 {
		t.Fatalf("allowed %d", allowed)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.destination_dispatch_limits SET blocked_until=now()-interval '1 second' WHERE project_id=$1::uuid", tenant.project); err != nil {
		t.Fatal(err)
	}
	if wait, err := s.paceDestination(ctx, scope, *job, 200); wait != 0 || err != nil {
		t.Fatalf("after cooldown %v %v", wait, err)
	}
}

func TestDestinationPacedConfig(t *testing.T) {
	key := make([]byte, 32)
	block, _ := aes.NewCipher(key)
	aead, _ := cipher.NewGCMWithRandomNonce(block)
	project := "10000000-0000-4000-8000-000000000001"
	dest := "10000000-0000-4000-8000-000000000002"
	resolve, err := newProjectDeliveryResolver(project, key)
	if err != nil {
		t.Fatal(err)
	}
	for _, rate := range []string{"17", "201", "0", "null"} {
		payload := []byte(`{"url":"https://example.com/receiver","secret":"fixture","dispatch_rps":` + rate + "}")
		sealed := aead.Seal(nil, nil, payload, []byte("paced:hookstride:go-destination:v1:"+project+":"+dest))
		target, err := resolve(deliveryJob{destination: dest, config: sealed})
		if (rate == "17" && (err != nil || target.dispatchRPS != 17)) || (rate != "17" && err == nil) {
			t.Fatalf("rate %s: %v", rate, err)
		}
	}
}

func TestDestinationPacingWake(t *testing.T) {
	s := fleetPageSchedule{wake: newDeliveryWakeups()}
	s.replace([]deliveryWorker{{}})
	_, i, g := s.next()
	started := time.Now()
	s.unavailable(i, g)
	signal := s.wake.next()
	s.pacedReady(i, g)
	select {
	case <-signal:
	default:
		t.Fatal("missed wake")
	}
	s.unavailable(i, g, started)
	if _, index, _ := s.next(); index != i {
		t.Fatal("lost wake")
	}
	s.replace([]deliveryWorker{{}})
	s.unavailable(0, s.generation)
	s.pacedReady(i, g)
	if _, index, _ := s.next(); index != -1 {
		t.Fatal("stale page wake")
	}
}
