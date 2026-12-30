package main

import (
	"context"
	"errors"
	"testing"
	"testing/synctest"
	"time"
)

func TestFleetModeSelection(t *testing.T) {
	const target = "11111111-1111-1111-1111-111111111111"
	if fleet, err := fleetDeliveryMode("", "pilot", "list"); err != nil || fleet {
		t.Fatalf("legacy selection changed: %v %v", fleet, err)
	}
	if fleet, err := fleetDeliveryMode(target, "", ""); err != nil || !fleet {
		t.Fatalf("bound fleet rejected: %v %v", fleet, err)
	}
	for _, settings := range [][3]string{
		{target, "pilot", ""}, {target, "", "list"},
		{"invalid", "", ""}, {"00000000-0000-0000-0000-000000000000", "", ""},
	} {
		if _, err := fleetDeliveryMode(settings[0], settings[1], settings[2]); err == nil {
			t.Fatalf("invalid fleet binding accepted: %v", settings)
		}
	}
}

func TestFleetPageRotationAndStaleResult(t *testing.T) {
	s := &fleetPageSchedule{}
	makeWorker := func(id string) deliveryWorker {
		return deliveryWorker{target: deliveryTarget{scope: destinationScope{project: id}}}
	}
	if _, i, _ := s.next(); i != -1 || !s.pageVisited() {
		t.Fatal("empty fleet must be idle")
	}
	s.replace([]deliveryWorker{makeWorker("one"), makeWorker("two")})
	w, i, old := s.next()
	if w.target.scope.project != "one" || s.pageVisited() {
		t.Fatal("page advanced before all tenants got a slot")
	}
	w, _, _ = s.next()
	if w.target.scope.project != "two" || !s.pageVisited() {
		t.Fatal("second tenant did not receive a slot")
	}
	s.replace([]deliveryWorker{makeWorker("three")})
	s.unavailable(i, old)
	w, i, generation := s.next()
	if w.target.scope.project != "three" || i != 0 {
		t.Fatal("stale completion suppressed newly discovered tenant")
	}
	s.unavailable(i, generation)
	if _, i, _ := s.next(); i != -1 {
		t.Fatal("unavailable tenant was selected")
	}
	s.replace(nil)
	if _, i, _ := s.next(); i != -1 {
		t.Fatal("failed discovery retained stale tenant")
	}
}

func TestFleetPageWake(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()
		s := &fleetPageSchedule{wake: newDeliveryWakeups()}
		calls := 0
		go (deliveryWorker{}).runClaimsWithWakeups(ctx, 1, func(context.Context) (bool, error) {
			calls++
			if calls == 2 {
				return false, errors.New("claim failed")
			}
			return false, nil
		}, s.wake)
		synctest.Wait()
		s.replace(nil)
		synctest.Wait()
		if calls != 1 {
			t.Fatalf("empty page triggered claims: %d", calls)
		}
		s.replace([]deliveryWorker{{}})
		synctest.Wait()
		if calls != 2 {
			t.Fatalf("expected immediate claim on discovery, got %d calls", calls)
		}
		s.replace([]deliveryWorker{{}})
		time.Sleep(time.Second - time.Millisecond)
		synctest.Wait()
		if calls != 2 {
			t.Fatal("page refresh bypassed error backoff")
		}
		time.Sleep(time.Millisecond)
		synctest.Wait()
		if calls != 3 {
			t.Fatal("timer fallback failed")
		}
	})
}
