package main

import (
	"context"
	"errors"
	"slices"
	"testing"
)

func TestScheduledReplayPollBoundsAndDeduplication(t *testing.T) {
	var reservations []string
	reserve := func(_ context.Context, id string) error {
		reservations = append(reservations, id)
		return nil
	}
	err := pollScheduledReplay(context.Background(), "pinned-project", func(_ context.Context, project string, limit int) ([]string, error) {
		if project != "pinned-project" || limit != 8 {
			t.Fatalf("unexpected project=%s limit=%d", project, limit)
		}
		return []string{"b", "", "b", "a"}, nil
	}, reserve)
	if err != nil || !slices.Equal(reservations, []string{"b", "a"}) {
		t.Fatalf("reservations=%v err=%v", reservations, err)
	}
	reservations = nil
	oversized := func(context.Context, string, int) ([]string, error) {
		return make([]string, scheduledReplayBatchSize+1), nil
	}
	if err := pollScheduledReplay(context.Background(), "p", oversized, reserve); err == nil || len(reservations) != 0 {
		t.Fatalf("oversized batch dispatched: %v %v", reservations, err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if !errors.Is(pollScheduledReplay(ctx, "p", oversized, reserve), context.Canceled) {
		t.Fatal("canceled context should abort before selecting destinations")
	}
	sentinel := errors.New("reservation failed")
	err = pollScheduledReplay(context.Background(), "p", func(context.Context, string, int) ([]string, error) {
		return []string{"a", "b"}, nil
	}, func(_ context.Context, id string) error {
		reservations = append(reservations, id)
		return sentinel
	})
	if !errors.Is(err, sentinel) || !slices.Equal(reservations, []string{"a"}) {
		t.Fatalf("failed batch should stop after first error: %v %v", reservations, err)
	}
}
