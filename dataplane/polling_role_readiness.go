package main

import (
	"context"
	"errors"
	"net"
	"net/url"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

var errPollingRuntimeUnavailable = errors.New("polling runtime database unavailable")

// Require an explicit, singular URL. Do not allow DSN service/host overrides,
// inherited defaults, fallback to the primary DB, or unverified remote TLS.
func parsePollingRuntimeDSN(raw string) (*pgxpool.Config, error) {
	u, err := url.Parse(raw)
	if err != nil || u == nil || (u.Scheme != "postgres" && u.Scheme != "postgresql") ||
		u.Hostname() == "" || u.User == nil || u.User.Username() == "" ||
		u.Path == "" || u.Path == "/" || u.Fragment != "" ||
		strings.Contains(u.Hostname(), ",") || strings.Contains(u.Path[1:], "/") {
		return nil, errPollingRuntimeUnavailable
	}
	password, ok := u.User.Password()
	if !ok || password == "" {
		return nil, errPollingRuntimeUnavailable
	}
	query, err := url.ParseQuery(u.RawQuery)
	if err != nil {
		return nil, errPollingRuntimeUnavailable
	}
	for key, values := range query {
		if len(values) != 1 || (key != "sslmode" && key != "sslrootcert") || values[0] == "" {
			return nil, errPollingRuntimeUnavailable
		}
	}
	ip := net.ParseIP(u.Hostname())
	loopback := ip != nil && ip.IsLoopback()
	sslmode := query.Get("sslmode")
	if sslmode != "verify-full" && !(loopback && sslmode == "disable") {
		return nil, errPollingRuntimeUnavailable
	}
	cfg, err := pgxpool.ParseConfig(raw)
	if err != nil || len(cfg.ConnConfig.Fallbacks) != 0 {
		return nil, errPollingRuntimeUnavailable
	}
	if sslmode == "verify-full" &&
		(cfg.ConnConfig.TLSConfig == nil || cfg.ConnConfig.TLSConfig.InsecureSkipVerify ||
			cfg.ConnConfig.TLSConfig.ServerName != u.Hostname()) {
		return nil, errPollingRuntimeUnavailable
	}
	cfg.MaxConns = 4
	cfg.MinConns = 0
	cfg.ConnConfig.RuntimeParams["synchronous_commit"] = "on"
	cfg.ConnConfig.RuntimeParams["statement_timeout"] = "3000"
	cfg.ConnConfig.RuntimeParams["lock_timeout"] = "2000"
	return cfg, nil
}

func openPollingRuntimePool(ctx context.Context, dsn, targetID string) (*pgxpool.Pool, error) {
	cfg, err := parsePollingRuntimeDSN(dsn)
	if err != nil {
		return nil, errPollingRuntimeUnavailable
	}
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, errPollingRuntimeUnavailable
	}
	if !pollingRuntimeReady(ctx, pool, targetID) {
		pool.Close()
		return nil, errPollingRuntimeUnavailable
	}
	return pool, nil
}

// This check must run on the actual execute-only listener connection, not a
// privileged probe DSN. Call before registering polling endpoints and on
// periodic readiness; never fall back to the primary intake/history pool.
func pollingRuntimeReady(ctx context.Context, db *pgxpool.Pool, targetID string) bool {
	if db == nil || !uuidPattern.MatchString(targetID) || targetID == "00000000-0000-0000-0000-000000000000" {
		return false
	}
	var ready bool
	err := db.QueryRow(ctx, "SELECT hookstride_data.polling_runtime_ready($1::uuid)", targetID).Scan(&ready)
	return err == nil && ready
}

// Short-lived readiness cache avoids repeated catalog scans for healthy
// requests while every SQL operation separately rechecks credential, role,
// project, destination, environment, expiry and commissioning epoch.
type pollingEndpoint struct {
	store        pollingStore
	check        func(context.Context) bool
	mu           sync.Mutex
	checkedUntil time.Time
	healthy      bool
}

func (p *pollingEndpoint) available(ctx context.Context) bool {
	if p == nil || p.store == nil || p.check == nil {
		return false
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	now := time.Now()
	if now.Before(p.checkedUntil) {
		return p.healthy
	}
	deadline, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	p.healthy = p.check(deadline)
	window := time.Second
	if p.healthy {
		window = 5 * time.Second
	}
	p.checkedUntil = now.Add(window)
	return p.healthy
}

func (p *pollingEndpoint) poll(ctx context.Context, digest [32]byte, target pollingTarget, limit int) ([]pollingEvent, error) {
	if !p.available(ctx) {
		return nil, errPollingRuntimeUnavailable
	}
	return p.store.poll(ctx, digest, target, limit)
}
func (p *pollingEndpoint) acknowledgePoll(ctx context.Context, digest [32]byte, target pollingTarget, position int64) (int64, error) {
	if !p.available(ctx) {
		return 0, errPollingRuntimeUnavailable
	}
	return p.store.acknowledgePoll(ctx, digest, target, position)
}

// Periodic receipt refresh uses only the distinct verified polling login.
// A lost or over-granted role cannot fake readiness; the receipt expires.
func maintainPollingRuntimeReceipt(ctx context.Context, pool *pgxpool.Pool, targetID string) {
	ticker := time.NewTicker(30 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			deadline, cancel := context.WithTimeout(ctx, 2*time.Second)
			pollingRuntimeReady(deadline, pool, targetID)
			cancel()
		}
	}
}
