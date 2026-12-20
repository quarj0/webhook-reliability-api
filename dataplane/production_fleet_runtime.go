package main

import (
	"context"
	"errors"
	"log"
	"net"
	"net/http"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

const (
	productionAPILogin     = "hookstride_prod_go_api"
	productionWorkerLogin = "hookstride_prod_go_worker"
)

// Reject fallback hosts, plaintext and unverified certificates before dialing.
// The live SQL binding check independently verifies the actual server session.
func productionDSNVerified(dsn, login string) bool {
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil {
		return false
	}
	conn := cfg.ConnConfig
	return conn.User == login && conn.Host != "" && conn.Port == 5432 &&
		len(conn.Fallbacks) == 0 && conn.TLSConfig != nil &&
		!conn.TLSConfig.InsecureSkipVerify && conn.TLSConfig.ServerName == conn.Host
}

// Do not confuse a syntactically valid fleet UUID or authenticated SQL login
// with the target's identity. The production runtime verifies the live
// database pin, its dedicated non-inheriting role, and the actual TLS session.
// This query exposes no project or customer data and cannot change authority.
func checkProductionFleetBinding(ctx context.Context, pool *pgxpool.Pool, expectedLogin, expectedTarget string) error {
	unavailable := errors.New("production fleet database binding unavailable")
	if (expectedLogin != productionAPILogin && expectedLogin != productionWorkerLogin) ||
		!uuidPattern.MatchString(expectedTarget) || expectedTarget == "00000000-0000-0000-0000-000000000000" {
		return unavailable
	}
	var ready bool
	err := pool.QueryRow(ctx, `
		SELECT session_user = $1::name AND current_user = session_user
			AND current_setting('session_replication_role') = 'origin'
			AND EXISTS (
				SELECT FROM pg_roles r WHERE r.rolname = session_user AND r.rolcanlogin
				AND NOT (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
				AND NOT EXISTS (SELECT FROM pg_auth_members m WHERE m.member = r.oid)
			)
			AND EXISTS (SELECT FROM pg_stat_ssl WHERE pid = pg_backend_pid() AND ssl)
			AND EXISTS (
				SELECT FROM hookstride_data.workspace_escrow_authority WHERE singleton AND id = $2::uuid
			)`, expectedLogin, expectedTarget).Scan(&ready)
	if err != nil || !ready {
		return unavailable
	}
	return nil
}

// A live schema proof refuses missing functions, PUBLIC execution grants,
// direct table privileges, unexpected executable definers or a wrong login.
func checkProductionAPIContract(ctx context.Context, pool *pgxpool.Pool) error {
	var ready bool
	if err := pool.QueryRow(ctx, `SELECT hookstride_data.api_contract_ready()`).Scan(&ready); err != nil || !ready {
		return errors.New("production Go ingress authorization contract unavailable")
	}
	return nil
}

// The listener exists only after startup has verified schema and authority.
// It is loopback-only and checks the currently running worker, rather than
// opening another process that could succeed while the worker is absent.
func productionWorkerReadinessHandler(lifetime context.Context, ready func(context.Context) error) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /ready/{$}", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Hookstride-Data-Plane", "go")
		w.Header().Set("Cache-Control", "no-store")
		ctx, cancel := context.WithTimeout(r.Context(), 1500*time.Millisecond)
		defer cancel()
		if lifetime.Err() != nil || ready(ctx) != nil || lifetime.Err() != nil {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"status": "not_ready"})
			return
		}
		writeJSON(w, http.StatusOK, map[string]string{"status": "ready"})
	})
	return mux
}

func startProductionWorkerReadiness(ctx context.Context, ready func(context.Context) error) (func(), error) {
	listener, err := net.Listen("tcp4", "127.0.0.1:8089")
	if err != nil {
		return nil, err
	}
	server := &http.Server{
		Handler:           productionWorkerReadinessHandler(ctx, ready),
		ReadHeaderTimeout: time.Second,
		ReadTimeout:       2 * time.Second,
		WriteTimeout:      2 * time.Second,
		IdleTimeout:       2 * time.Second,
		MaxHeaderBytes:    4096,
	}
	go func() {
		if err := server.Serve(listener); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Fatal("production Go worker readiness listener failed")
		}
	}()
	return func() { _ = server.Close() }, nil
}
