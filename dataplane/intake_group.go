package main

import (
	"context"
	"errors"
	"sync"
	"time"
)

// Only requests already waiting for the same route share a commit. There is
// no timer on an idle route. The caller holds its HTTP slot until completion.
type intakeQueue[K comparable, V any] struct {
	mu      sync.Mutex
	limit   int
	collect time.Duration
	waiting map[K][]V
}

func (q *intakeQueue[K, V]) add(key K, value V, commit func(K, []V)) {
	q.mu.Lock()
	if q.waiting == nil {
		q.waiting = make(map[K][]V)
	}
	calls, active := q.waiting[key]
	q.waiting[key] = append(calls, value)
	q.mu.Unlock()
	if !active {
		go q.drain(key, commit)
	}
}

func (q *intakeQueue[K, V]) drain(key K, commit func(K, []V)) {
	if q.collect > 0 {
		time.Sleep(q.collect)
	}
	for {
		q.mu.Lock()
		queue := q.waiting[key]
		if len(queue) == 0 {
			delete(q.waiting, key)
			q.mu.Unlock()
			return
		}
		n := min(len(queue), q.limit)
		calls := queue[:n:n]
		q.waiting[key] = queue[n:]
		q.mu.Unlock()
		commit(key, calls)
		// Drop references to completed payloads even if a busy route keeps
		// the queue backing array alive for subsequent batches.
		clear(calls)
	}
}

type outboundRoute struct {
	key      [32]byte
	endpoint string
}

type groupedIntake struct {
	postgresStore
	observeWait func(time.Duration)
	observeCommit func(time.Duration,int)
	atomicOutbound bool
	outbound    intakeQueue[outboundRoute, *intakeCall]
	incoming    intakeQueue[managedRoute, *inboundCall]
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
	return &groupedIntake{
		postgresStore: store,
		outbound:      intakeQueue[outboundRoute, *intakeCall]{limit: 16},
		incoming:      intakeQueue[managedRoute, *inboundCall]{limit: 8},
	}
}

func (g *groupedIntake) accept(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	if !input.WithDetail || input.ReplayedFrom != "" || len(input.Deliveries) != 1 {
		return g.postgresStore.accept(ctx, key, input)
	}
	call := &intakeCall{ctx: ctx, input: input, done: make(chan intakeResult, 1)}
	if g.observeWait != nil {
		call.queued = time.Now()
	}
	g.outbound.add(outboundRoute{key, input.Deliveries[0].Endpoint}, call, g.commitOutbound)
	result := <-call.done
	return result.events, result.duplicate, result.err
}

func (g *groupedIntake) single(key [32]byte, c *intakeCall) {
	started:=time.Now()
	events, dup, err := g.acceptOne(c.ctx, key, c.input)
	if g.observeCommit!=nil {g.observeCommit(time.Since(started),1)}
	c.done <- intakeResult{events, dup, err}
}

func (g *groupedIntake) commitOutbound(route outboundRoute, calls []*intakeCall) {
	active := calls[:0]
	var keys, types, payloads []string
	var fingerprints [][]byte
	for _, c := range calls {
		if g.observeWait != nil {
			g.observeWait(time.Since(c.queued))
		}
		if err := c.ctx.Err(); err != nil {
			c.done <- intakeResult{err: err}
			continue
		}
		active = append(active, c)
		item := c.input.Deliveries[0]
		keys = append(keys, c.input.Key)
		types = append(types, item.Type)
		payloads = append(payloads, string(item.Payload))
		fingerprints = append(fingerprints, c.input.Fingerprint[:])
	}
	if len(active) == 0 {
		return
	}
	if len(active) == 1 {
		g.single(route.key, active[0])
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	started:=time.Now()
	var records []bulkResult
	var err error
	args:=[]any{route.key[:],route.endpoint,keys,fingerprints,types,payloads}
	if g.atomicOutbound {
		records,err=g.atomicOutboundGroup(ctx,len(active),args...)
	} else {
		records,err=g.bulkIntake(ctx,outboundBulkStatement,len(active),args...)
	}
	if g.observeCommit!=nil {g.observeCommit(time.Since(started),len(active))}
	for i, c := range active {
		if errors.Is(err, errRetrySeparately) {
			g.single(route.key, c)
		} else if err != nil {
			c.done <- intakeResult{err: err}
		} else {
			item := c.input.Deliveries[0]
			ev := event{ID: records[i].id, createdAt: records[i].createdAt, Endpoint: item.Endpoint, Type: item.Type, payload: item.Payload, Status: "pending"}
			c.done <- intakeResult{events: []event{ev}}
		}
	}
}
