package main

import (
	"testing"
	"time"
)

func TestObservationFreshnessNeverFabricatesUnknownAge(t *testing.T) {
	served := time.Date(2026, 12, 22, 14, 12, 0, 0, time.UTC)
	for _, unknown := range []time.Time{{}, served.Add(time.Millisecond)} {
		got := observationServed(unknown, served)
		if got.ObservationAgeMS != nil || !got.ServedAt.Equal(served) {
			t.Fatalf("unknown or skewed timestamp has fabricated freshness: %+v", got)
		}
	}
	got := observationServed(served.Add(-1234*time.Millisecond), served)
	if got.ObservationAgeMS == nil || *got.ObservationAgeMS != 1234 {
		t.Fatalf("incorrect actual observed age: %+v", got)
	}
}
