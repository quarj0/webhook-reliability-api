package main

import (
	"context"
	"errors"
	"time"
)

const (
	scheduledReplayPollInterval = 5 * time.Second
	scheduledReplayBatchSize    = 8
)

// A future start-up capability check must verify the restricted function
// exists, has the expected revision, and is executable by the pinned worker.
// Do not add a start-up call until the trusted publisher and role tests pass.
func (s postgresStore) runScheduledReplaySweeps(ctx context.Context, project string, destinations func(context.Context, string, int) ([]string, error)) error {
	if project == "" || destinations == nil {
		return nil
	}
	ticker := time.NewTicker(scheduledReplayPollInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-ticker.C:
			if err := s.runScheduledReplaySweep(ctx, project, destinations); err != nil {
				return err
			}
		}
	}
}

func (s postgresStore) runScheduledReplaySweep(ctx context.Context, project string, destinations func(context.Context, string, int) ([]string, error)) error {
	return pollScheduledReplay(ctx, project, destinations, func(ctx context.Context, destination string) error {
		var reserved bool
		return s.db.QueryRow(ctx, `SELECT hookstride_data.reserve_scheduled_replay($1::uuid, $2::uuid)`, project, destination).Scan(&reserved)
	})
}

func pollScheduledReplay(ctx context.Context, project string, destinations func(context.Context, string, int) ([]string, error), reserve func(context.Context, string) error) error {
	if project == "" || destinations == nil || reserve == nil {
		return nil
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	sweepCtx, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
	defer cancel()
	rows, err := destinations(sweepCtx, project, scheduledReplayBatchSize)
	if err != nil {
		return err
	}
	if len(rows) > scheduledReplayBatchSize {
		return errors.New("scheduled replay query exceeded destination limit")
	}
	seen := make(map[string]bool, len(rows))
	for _, d := range rows {
		if d == "" || seen[d] {
			continue
		}
		if err := sweepCtx.Err(); err != nil {
			return err
		}
		seen[d] = true
		if err := reserve(sweepCtx, d); err != nil {
			return err
		}
	}
	return nil
}
