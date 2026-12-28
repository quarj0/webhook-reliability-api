package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// The disposable full-schema fixture has already committed one synthetic
// current-xid receipt origin. This real restricted TLS proof login can bind
// fresh edge attestations to that historical receipt, never create or debit
// a receipt. A provider retry receives a new edge nonce.
func TestVersionedBearerReceiptRestrictedHTTPS(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_BEARER_PROOF_DSN")
	if dsn == "" {
		t.Skip("disposable bearer proof fixture only")
	}
	if os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
		t.Fatal("disposable hosted fixture required")
	}
	provider := os.Getenv("HOOKSTRIDE_BEARER_PROOF_PROVIDER")
	source := os.Getenv("HOOKSTRIDE_BEARER_PROOF_SOURCE")
	project := os.Getenv("HOOKSTRIDE_BEARER_PROOF_PROJECT")
	activation := os.Getenv("HOOKSTRIDE_BEARER_PROOF_ACTIVATION")
	receipt := os.Getenv("HOOKSTRIDE_BEARER_PROOF_RECEIPT")
	profile := os.Getenv("HOOKSTRIDE_BEARER_PROOF_PROFILE")
	first := os.Getenv("HOOKSTRIDE_BEARER_PROOF_NONCE_ONE")
	second := os.Getenv("HOOKSTRIDE_BEARER_PROOF_NONCE_TWO")
	raw, err := base64.StdEncoding.Strict().DecodeString(os.Getenv("HOOKSTRIDE_BEARER_PROOF_BODY"))
	if err != nil || len(raw) == 0 || len(raw) > maxPayload {
		t.Fatal("invalid synthetic notification")
	}
	snapshot, err := hex.DecodeString(os.Getenv("HOOKSTRIDE_BEARER_PROOF_SNAPSHOT"))
	if err != nil || len(snapshot) != 32 || !uuidPattern.MatchString(source) ||
		!uuidPattern.MatchString(project) || !uuidPattern.MatchString(activation) ||
		!uuidPattern.MatchString(receipt) || !bearerNoncePattern.MatchString(first) ||
		!bearerNoncePattern.MatchString(second) || first == second {
		t.Fatal("invalid synthetic proof identity")
	}
	credential := bearerFixtureToken
	header := "X-Telegram-Bot-Api-Secret-Token"
	if provider == "chargebee" {
		credential = "Basic " + base64.StdEncoding.EncodeToString([]byte("synthetic:chargebee-secret"))
		header = "Authorization"
	} else if provider != "telegram" {
		t.Fatal("unsupported synthetic provider")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	db, err := pgx.Connect(ctx, dsn)
	if err != nil {
		t.Fatal("restricted proof connection unavailable")
	}
	defer db.Close(ctx)
	var tls bool
	if err := db.QueryRow(ctx, "SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()").Scan(&tls); err != nil || !tls {
		t.Fatal("restricted proof connection is not TLS")
	}

	key := bytes.Repeat([]byte{17}, 32)
	path := "/ingest/v2/" + source + "/"
	stamp := time.Now().UTC().Truncate(time.Second)
	origin := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, readErr := io.ReadAll(http.MaxBytesReader(w, r.Body, maxPayload))
		if readErr != nil || !bytes.Equal(body, raw) {
			http.Error(w, "invalid", 400)
			return
		}
		got, proofErr := verifyBearerProviderNotification(r, source, provider, credential,
			bearerFixtureHost, profile, key, body, time.Now())
		if proofErr != nil {
			http.Error(w, "rejected", 401)
			return
		}
		var bound bool
		bindErr := db.QueryRow(r.Context(), `
		    SELECT hookstride_data.versioned_bearer_bind_receipt(
		      $1::uuid,$2::uuid,$3::uuid,$4::bytea,$5::text,$6::text,$7::text,$8::text,
		      $9::uuid,true,$10::uuid,$11::bytea,$12::timestamptz,$13::text,$14::text)`,
			source, project, activation, snapshot, provider, string(body), got.key, got.eventType,
			receipt, got.edgeNonce, got.edgeProofDigest[:], got.edgeIssuedAt,
			bearerFixtureHost, got.edgeProfile).Scan(&bound)
		if bindErr != nil {
			var pgErr *pgconn.PgError
			if errors.As(bindErr, &pgErr) && pgErr.Code == "HS409" {
				http.Error(w, "proof already used", 409)
				return
			}
			if errors.As(bindErr, &pgErr) {
				t.Errorf("restricted proof bind refused SQLSTATE %s", pgErr.Code)
			}
			http.Error(w, "proof unavailable", 503)
			return
		}
		if !bound {
			http.Error(w, "proof unavailable", 503)
			return
		}
		w.WriteHeader(200)
	}))
	defer origin.Close()
	var calls atomic.Int32
	edge := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.TLS == nil || !r.TLS.HandshakeComplete || r.Host != bearerFixtureHost ||
			r.Method != http.MethodPost || r.URL.EscapedPath() != path || r.URL.RawQuery != "" {
			http.Error(w, "edge rejected", 401)
			return
		}
		body, readErr := io.ReadAll(http.MaxBytesReader(w, r.Body, maxPayload))
		if readErr != nil {
			http.Error(w, "invalid", 400)
			return
		}
		out, requestErr := http.NewRequestWithContext(r.Context(), http.MethodPost, origin.URL+path, bytes.NewReader(body))
		if requestErr != nil {
			http.Error(w, "invalid", 400)
			return
		}
		out.Host = bearerFixtureHost
		out.Header = r.Header.Clone()
		nonce := first
		if calls.Add(1) > 2 {
			nonce = second
		}
		signBearerFixtureNonce(out, body, key, stamp.Unix(), source, provider, nonce, profile)
		res, forwardErr := origin.Client().Do(out)
		if forwardErr != nil {
			http.Error(w, "origin unavailable", 503)
			return
		}
		defer res.Body.Close()
		w.WriteHeader(res.StatusCode)
		_, _ = io.Copy(w, res.Body)
	}))
	defer edge.Close()
	for _, expected := range []int{200, 409, 200} {
		r, err := http.NewRequestWithContext(ctx, http.MethodPost, edge.URL+path, bytes.NewReader(raw))
		if err != nil {
			t.Fatal("synthetic request unavailable")
		}
		r.Host = bearerFixtureHost
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set(header, credential)
		// Only the actual synthetic edge may add/replace the proof.
		r.Header.Set(bearerEdgeProofHeader, "untrusted")
		res, err := edge.Client().Do(r)
		if err != nil {
			t.Fatal("synthetic edge request failed")
		}
		_, _ = io.Copy(io.Discard, res.Body)
		res.Body.Close()
		if res.StatusCode != expected {
			t.Fatalf("proof status %d, want %d", res.StatusCode, expected)
		}
	}
	if calls.Load() != 3 {
		t.Fatal("unexpected proof request count")
	}
}
