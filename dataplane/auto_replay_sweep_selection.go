package main

import (
	"sort"
	"time"
)

const (
	sweepCandidateLimit = 256
	sweepBatchLimit     = 32
)

// These values are snapshots from verified DB scope, not API arguments.
// Selection is inert: the future reservation transaction must repeat every
// predicate after locking the destination and original event.
type replaySweepScope struct {
	project, environment string
	epoch                int64
}

type replaySweepCandidate struct {
	scope                   replaySweepScope
	event, destination      string
	eventPolicy, livePolicy string
	plan, trigger           string
	state, failure          string
	status, count, cap      int
	failedAt, dueAt         time.Time
	policyExpiresAt         time.Time
	active, manual, pending bool
	legacy                  bool
}

func selectReplaySweep(now time.Time, scope replaySweepScope, rows []replaySweepCandidate, limit int) []replaySweepCandidate {
	if now.IsZero() || scope.project == "" || scope.environment != "production" || scope.epoch <= 0 ||
		len(rows) > sweepCandidateLimit || limit <= 0 {
		return nil
	}
	limit = min(limit, sweepBatchLimit)
	hits := make(map[string]int, len(rows))
	for _, row := range rows {
		if row.scope == scope {
			hits[row.event]++
		}
	}
	eligible := make([]replaySweepCandidate, 0, len(rows))
	for _, row := range rows {
		if row.scope != scope || hits[row.event] != 1 || row.event == "" || row.destination == "" ||
			row.plan != "team" || row.trigger != "scheduled_sweeps" || row.cap < 1 || row.cap > 10 ||
			row.count < 0 || row.count >= row.cap || (row.legacy && row.cap == 1) ||
			!row.active || row.manual || row.pending || row.state != "failed" ||
			row.failure != "receiver_http" || row.status < 500 || row.status > 599 ||
			len(row.livePolicy) != 32 || row.eventPolicy != row.livePolicy || !row.policyExpiresAt.After(now) ||
			!row.failedAt.After(now.Add(-autoReplayWindow)) || row.failedAt.After(now) ||
			row.dueAt.Before(row.failedAt) || row.dueAt.After(now) {
			continue
		}
		eligible = append(eligible, row)
	}
	sort.Slice(eligible, func(i, j int) bool {
		if eligible[i].dueAt.Equal(eligible[j].dueAt) {
			return eligible[i].event < eligible[j].event
		}
		return eligible[i].dueAt.Before(eligible[j].dueAt)
	})
	selected := eligible[:0]
	destinations := make(map[string]bool, limit)
	for _, row := range eligible {
		if destinations[row.destination] {
			continue
		}
		destinations[row.destination] = true
		selected = append(selected, row)
		if len(selected) == limit {
			break
		}
	}
	return selected
}
