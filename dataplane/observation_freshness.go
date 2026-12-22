package main

import "time"

// ObservationServing is calculated when serializing, not when caching a snapshot.
// A negative wall-clock difference represents unknown age rather than instant freshness.
type observationServing struct {
	ServedAt         time.Time `json:"served_at"`
	ObservationAgeMS *int64    `json:"observation_age_ms"`
}

func observationServed(observed, served time.Time) observationServing {
	result := observationServing{ServedAt: served.UTC()}
	if !observed.IsZero() && !served.Before(observed) {
		age := served.Sub(observed).Milliseconds()
		result.ObservationAgeMS = &age
	}
	return result
}
