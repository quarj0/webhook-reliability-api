package main

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// The hosted, network-isolated fixture runs the exact operator installers
// before seeding a single pending reserved replay. This must exercise the
// real Go worker claim, restricted dispatch SQL, signed receiver and finish.
func TestCommissionedReplayActualClaimDispatch(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_STAGING_REPLAY_FIXTURE") != "1" {
		t.Skip("requires exact disposable staging fixture")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	config, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil || config.ConnConfig.Database != "hookstride_go_staging" || config.ConnConfig.Host != "127.0.0.1" {
		t.Fatal("expected isolated localhost staging fixture")
	}
	admin, err := pgxpool.NewWithConfig(ctx, config.Copy())
	if err != nil {
		t.Fatal(err)
	}
	defer admin.Close()
	const project = "11111111-1111-1111-1111-111111111111"
	const destination = "55555555-5555-5555-5555-555555555555"
	const eventID = "66666666-6666-6666-6666-666666666666"
	var count int
	if err := admin.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.projects").Scan(&count); err != nil || count != 1 {
		t.Fatal("expected one fixture project")
	}
	var state string
	var unleased bool
	if err := admin.QueryRow(ctx, `SELECT e.status,o.lease_token IS NULL FROM hookstride_data.events e JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id WHERE e.id=$1::uuid AND e.project_id=$2::uuid AND e.destination_id=$3::uuid`, eventID, project, destination).Scan(&state, &unleased); err != nil || state != "pending" || !unleased {
		t.Fatal("expected pending unclaimed fixture replay")
	}
	// Every connection uses the real restricted session identity. The owner
	// is used only for initial fixture checks and verifying the final receipt.
	config.AfterConnect = func(ctx context.Context, conn *pgx.Conn) error {
		_, err := conn.Exec(ctx, "SET SESSION AUTHORIZATION hookstride_go_fleet_worker; SET hookstride.delivery_epoch='1'")
		return err
	}
	restricted, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		t.Fatal(err)
	}
	defer restricted.Close()
	enabled, err := commissionedReplayMode(ctx, restricted, "1", true)
	if err != nil || !enabled {
		t.Fatalf("restricted replay startup: %v", err)
	}
	if err := refreshReplayWorkerReceipt(ctx, restricted); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "staging-replay-fixture-secret", eventID, destination)
		calls.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker := deliveryWorker{
		store:  postgresStore{restricted},
		target: deliveryTarget{scope: destinationScope{project, ""}, url: receiver.URL, secret: []byte("staging-replay-fixture-secret"), autoReplayPolicy: bytes.Repeat([]byte{0x11}, 32)},
		resolveTarget: func(job deliveryJob) (deliveryTarget, error) {
			return deliveryTarget{scope: destinationScope{project, job.destination}, url: receiver.URL, secret: []byte("staging-replay-fixture-secret"), autoReplayPolicy: bytes.Repeat([]byte{0x11}, 32)}, nil
		},
		client: receiver.Client(), commissioned: true, commissionedReplay: true,
	}
	runClaim(t, ctx, worker, true)
	if calls.Load() != 1 {
		t.Fatalf("signed reserved replay dispatched %d times, want 1", calls.Load())
	}
	checkAttempt(t, ctx, admin, eventID, 2, http.StatusNoContent, "delivered", "delivered")
	var consumed int
	if err := admin.QueryRow(ctx, "SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE allocation_id='22222222-2222-2222-2222-222222222222'").Scan(&consumed); err != nil || consumed != 1 {
		t.Fatalf("automatic replay changed charged allowance: %d, %v", consumed, err)
	}
	runClaim(t, ctx, worker, false)
}
