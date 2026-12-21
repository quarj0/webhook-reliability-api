package main

import (
	"context"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type diagnosticTracer struct {
	mu sync.Mutex
	tx map[*pgx.Conn]time.Time
	ms map[string][]float64
}
type diagnosticTraceKey struct{}
type diagnosticSpan struct {
	sql   string
	start time.Time
}

func (d *diagnosticTracer) timing(name string, elapsed time.Duration) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.ms[name] = append(d.ms[name], float64(elapsed)/float64(time.Millisecond))
}

func (d *diagnosticTracer) TraceAcquireStart(ctx context.Context, _ *pgxpool.Pool, _ pgxpool.TraceAcquireStartData) context.Context {
	return context.WithValue(ctx, diagnosticTraceKey{}, time.Now())
}
func (d *diagnosticTracer) TraceAcquireEnd(ctx context.Context, _ *pgxpool.Pool, _ pgxpool.TraceAcquireEndData) {
	d.timing("acquire", time.Since(ctx.Value(diagnosticTraceKey{}).(time.Time)))
}
func (d *diagnosticTracer) TraceQueryStart(ctx context.Context, _ *pgx.Conn, data pgx.TraceQueryStartData) context.Context {
	if strings.HasPrefix(data.SQL, "WITH route AS MATERIALIZED") {
		if payloads, ok := data.Args[len(data.Args)-1].([]string); ok {
			d.mu.Lock()
			d.ms["batch_size"] = append(d.ms["batch_size"], float64(len(payloads)))
			d.mu.Unlock()
		}
	}
	return context.WithValue(ctx, diagnosticTraceKey{}, diagnosticSpan{data.SQL, time.Now()})
}
func (d *diagnosticTracer) TraceQueryEnd(ctx context.Context, conn *pgx.Conn, _ pgx.TraceQueryEndData) {
	s := ctx.Value(diagnosticTraceKey{}).(diagnosticSpan)
	switch {
	case s.sql == "begin":
		d.mu.Lock()
		d.tx[conn] = s.start
		d.mu.Unlock()
	case s.sql == "commit" || s.sql == "rollback":
		d.mu.Lock()
		start, ok := d.tx[conn]
		delete(d.tx, conn)
		d.mu.Unlock()
		if ok {
			d.timing("transaction", time.Since(start))
		}
		if s.sql == "commit" {
			d.timing("commit", time.Since(s.start))
		}
	case strings.Contains(s.sql, "accept_single_event"):
		d.timing("single_implicit_transaction", time.Since(s.start))
	}
}
func (d *diagnosticTracer) TraceBatchStart(ctx context.Context, _ *pgx.Conn, data pgx.TraceBatchStartData) context.Context {
	d.mu.Lock()
	d.ms["batch_size"] = append(d.ms["batch_size"], float64(data.Batch.Len()))
	d.mu.Unlock()
	return context.WithValue(ctx, diagnosticTraceKey{}, time.Now())
}
func (*diagnosticTracer) TraceBatchQuery(context.Context, *pgx.Conn, pgx.TraceBatchQueryData) {}
func (d *diagnosticTracer) TraceBatchEnd(ctx context.Context, _ *pgx.Conn, _ pgx.TraceBatchEndData) {
	d.timing("batch_implicit_transaction", time.Since(ctx.Value(diagnosticTraceKey{}).(time.Time)))
}

type sampleSummary struct {
	Count               int
	P50, P95, P99, P999 float64
}

func summarizeSamples(v []float64) sampleSummary {
	if len(v) == 0 {
		return sampleSummary{}
	}
	slices.Sort(v)
	return sampleSummary{len(v), loadPercentile(v, .5), loadPercentile(v, .95), loadPercentile(v, .99), loadPercentile(v, .999)}
}
