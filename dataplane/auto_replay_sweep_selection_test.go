package main

import (
	"strings"
	"testing"
	"time"
)

func TestScheduledReplaySelection(t *testing.T) {
	now := time.Date(2026, 12, 20, 12, 0, 0, 0, time.UTC)
	scope := replaySweepScope{"project", "production", 1}
	policy := strings.Repeat("a", 32)
	valid := replaySweepCandidate{
		scope: scope, event: "a", destination: "a",
		plan: "team", trigger: "scheduled_sweeps", state: "failed", failure: "receiver_http",
		status: 503, count: 9, cap: 10, active: true, eventPolicy: policy, livePolicy: policy,
		failedAt: now.Add(-time.Hour), dueAt: now, policyExpiresAt: now.Add(time.Minute),
	}
	if got := selectReplaySweep(now, scope, []replaySweepCandidate{valid}, 1); len(got) != 1 {
		t.Fatal("valid final reservation was not selected")
	}
	for name, edit := range map[string]func(*replaySweepCandidate){
		"other tenant":    func(c *replaySweepCandidate) { c.scope.project = "other" },
		"testing":         func(c *replaySweepCandidate) { c.scope.environment = "testing" },
		"stale authority": func(c *replaySweepCandidate) { c.scope.epoch++ },
		"flex":            func(c *replaySweepCandidate) { c.plan = "flex" },
		"free":            func(c *replaySweepCandidate) { c.plan = "free" },
		"unknown plan":    func(c *replaySweepCandidate) { c.plan = "" },
		"recovery only":   func(c *replaySweepCandidate) { c.trigger = "on_recovery" },
		"exhausted":       func(c *replaySweepCandidate) { c.count = c.cap },
		"overlarge cap":   func(c *replaySweepCandidate) { c.cap = 11 },
		"legacy marker":   func(c *replaySweepCandidate) { c.cap, c.count, c.legacy = 1, 0, true },
		"expired window":  func(c *replaySweepCandidate) { c.failedAt = now.Add(-48 * time.Hour) },
		"future due":      func(c *replaySweepCandidate) { c.dueAt = now.Add(time.Nanosecond) },
		"expired policy":  func(c *replaySweepCandidate) { c.policyExpiresAt = now },
		"policy changed":  func(c *replaySweepCandidate) { c.livePolicy = strings.Repeat("b", 32) },
		"manual replay":   func(c *replaySweepCandidate) { c.manual = true },
		"pending replay":  func(c *replaySweepCandidate) { c.pending = true },
		"paused":          func(c *replaySweepCandidate) { c.active = false },
		"auth failure":    func(c *replaySweepCandidate) { c.status = 403 },
		"non-http":        func(c *replaySweepCandidate) { c.failure = "network" },
		"not failed":      func(c *replaySweepCandidate) { c.state = "delivered" },
	} {
		t.Run(name, func(t *testing.T) {
			reject := valid
			edit(&reject)
			if got := selectReplaySweep(now, scope, []replaySweepCandidate{reject}, 1); len(got) != 0 {
				t.Fatal("ineligible event selected")
			}
		})
	}
	b, c, d := valid, valid, valid
	b.event, b.destination = "b", "b"
	c.event, c.dueAt = "c", now.Add(-time.Minute)
	d.event = "d" // same destination as c and a
	got := selectReplaySweep(now, scope, []replaySweepCandidate{b, d, valid, c}, 2)
	if len(got) != 2 || got[0].event != "c" || got[1].event != "b" {
		t.Fatalf("unexpected batch: %+v", got)
	}
	if len(selectReplaySweep(now, scope, []replaySweepCandidate{valid, valid}, 1)) != 0 ||
		len(selectReplaySweep(now, scope, make([]replaySweepCandidate, sweepCandidateLimit+1), 1)) != 0 {
		t.Fatal("ambiguous or oversized candidate batch must fail closed")
	}
}
