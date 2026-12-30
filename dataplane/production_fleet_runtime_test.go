package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestProductionFleetBindingRejectsInvalidPinsBeforeConnecting(t *testing.T) {
	for _, input := range [][2]string{
		{"postgres", "11111111-1111-1111-1111-111111111111"},
		{productionAPILogin, "00000000-0000-0000-0000-000000000000"},
		{productionWorkerLogin, "invalid"},
	} {
		if err := checkProductionFleetBinding(context.Background(), nil, input[0], input[1]); err == nil {
			t.Fatal("invalid production binding accepted")
		}
	}
}

func TestProductionWorkerReadinessFailsClosedDuringDrain(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	ready := true
	calls := 0
	handler := productionWorkerReadinessHandler(ctx, func(context.Context) error {
		calls++
		if !ready {
			return errors.New("authority unavailable")
		}
		return nil
	})
	check := func(path string, expected int) {
		t.Helper()
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, httptest.NewRequest(http.MethodGet, path, nil))
		if response.Code != expected {
			t.Fatalf("got %d want %d", response.Code, expected)
		}
	}
	check("/ready/", http.StatusOK)
	ready = false
	check("/ready/", http.StatusServiceUnavailable)
	cancel()
	ready = true
	check("/ready/", http.StatusServiceUnavailable)
	check("/health/", http.StatusNotFound)
	if calls != 2 {
		t.Fatalf("unexpected readiness calls: %d", calls)
	}
}

func TestProductionDSNRejectsUnverifiedOrWrongRole(t *testing.T) {
	for _, dsn := range []string{
		"postgresql://hookstride_prod_go_worker@fixture-db:5432/fixture?sslmode=disable",
		"postgresql://hookstride_prod_go_worker@fixture-db:5432/fixture?sslmode=require",
		"postgresql://postgres@fixture-db:5432/fixture?sslmode=verify-full",
		"postgresql://hookstride_prod_go_worker@fixture-db:5433/fixture?sslmode=verify-full",
		"postgresql://hookstride_prod_go_worker@fixture-db,other-db:5432/fixture?sslmode=verify-full",
	} {
		if productionDSNVerified(dsn, productionWorkerLogin) {
			t.Fatal("unexpected production DSN accepted")
		}
	}
}
