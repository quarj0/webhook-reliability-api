package main

import (
	"context"
	"errors"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// Each active credential has a short-lived writer. Requests already waiting while
// PostgreSQL commits may share the next commit. Single arrivals incur no timer.
type groupedIntake struct {
	postgresStore
	batchLimit  int
	observeWait func(time.Duration)
	mu          sync.Mutex
	waiting     map[[32]byte][]*intakeCall
}

type intakeCall struct {
	queued time.Time
	ctx    context.Context
	input  acceptance
	done   chan intakeResult
}

type intakeResult struct {
	events    []event
	duplicate bool
	err       error
}

func newGroupedIntake(store postgresStore) *groupedIntake {
	return &groupedIntake{postgresStore: store, batchLimit: 16, waiting: make(map[[32]byte][]*intakeCall)}
}

func (g *groupedIntake) accept(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	if !input.WithDetail || input.ReplayedFrom != "" || len(input.Deliveries) != 1 {
		return g.postgresStore.accept(ctx, key, input)
	}
	call := &intakeCall{ctx: ctx, input: input, done: make(chan intakeResult, 1)}
	if g.observeWait != nil {
		call.queued = time.Now()
	}
	g.mu.Lock()
	queue, active := g.waiting[key]
	g.waiting[key] = append(queue, call)
	g.mu.Unlock()
	if !active {
		go g.drain(key)
	}
	// Keep the HTTP admission slot until the writer has released the request,
	// even if the client disconnects while PostgreSQL is busy.
	result := <-call.done
	return result.events, result.duplicate, result.err
}

func (g *groupedIntake) drain(key [32]byte) {
	for {
		g.mu.Lock()
		queue := g.waiting[key]
		if len(queue) == 0 {
			delete(g.waiting, key)
			g.mu.Unlock()
			return
		}
		n := min(len(queue), g.batchLimit)
		calls := queue[:n:n]
		g.waiting[key] = queue[n:]
		g.mu.Unlock()

		active := calls[:0]
		for _, c := range calls {
			if g.observeWait != nil {
				g.observeWait(time.Since(c.queued))
			}
			if err := c.ctx.Err(); err != nil {
				c.done <- intakeResult{err: err}
				continue
			}
			active = append(active, c)
		}
		switch len(active) {
		case 0:
		case 1:
			g.single(key, active[0])
		default:
			g.commitGroup(key, active)
		}
	}
}

func (g *groupedIntake) single(key [32]byte, c *intakeCall) {
	events, dup, err := g.acceptOne(c.ctx, key, c.input)
	c.done <- intakeResult{events, dup, err}
}

func (g *groupedIntake) commitGroup(key [32]byte, calls []*intakeCall) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	var batch pgx.Batch
	for _, c := range calls {
		batch.Queue(singleStatement, singleArgs(key, c.input)...)
	}
	rows := make([]intakeRow, len(calls))
	results := g.db.SendBatch(ctx, &batch)
	var err error
	for i := range rows {
		if err = rows[i].scan(results.QueryRow()); err != nil {
			break
		}
	}
	// The batch uses a single implicit PostgreSQL transaction. Close waits
	// for ReadyForQuery, including the commit outcome, before any HTTP 201.
	closeErr := results.Close()
	if err == nil {
		err = closeErr
	}
	var pgErr *pgconn.PgError
	if quotaFailure(err) || (errors.As(err, &pgErr) && strings.HasPrefix(pgErr.Code, "22")) {
		// PostgreSQL explicitly aborted this entire transaction. Adjudicate
		// each request separately for quota exhaustion or unrepresentable JSON.
		for _, c := range calls {
			g.single(key, c)
		}
		return
	}
	for i, c := range calls {
		if err != nil {
			c.done <- intakeResult{err: err}
			continue
		}
		events, dup, resultErr := g.singleResult(c.ctx, key, c.input, rows[i])
		c.done <- intakeResult{events, dup, resultErr}
	}
}
