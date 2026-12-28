package main

import (
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestDestinationTransportFoundation(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 10)
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatal(err)
	}
	var transport string
	if err := pool.QueryRow(ctx, `
		SELECT transport FROM hookstride_data.destinations
		WHERE project_id=$1::uuid AND id=$2::uuid
	`, tenant.project, tenant.endpoints[0]).Scan(&transport); err != nil || transport != "http" {
		t.Fatalf("legacy destination transport=%q err=%v", transport, err)
	}
	for _, value := range []string{"polling", "unknown"} {
		t.Run(value, func(t *testing.T) {
			_, err := pool.Exec(ctx, `
				INSERT INTO hookstride_data.destinations(project_id,id,transport)
				VALUES ($1::uuid,gen_random_uuid(),$2)
			`, tenant.project, value)
			var pgErr *pgconn.PgError
			if !errors.As(err, &pgErr) || pgErr.Code != "23514" ||
				pgErr.ConstraintName != "go_destination_http_transport_only" {
				t.Fatalf("unaccepted transport insert: %v", err)
			}
			_, err = pool.Exec(ctx, `
				UPDATE hookstride_data.destinations SET transport=$3
				WHERE project_id=$1::uuid AND id=$2::uuid
			`, tenant.project, tenant.endpoints[0], value)
			pgErr = nil
			if !errors.As(err, &pgErr) || pgErr.Code != "23514" ||
				pgErr.ConstraintName != "destination_transport_identity_guard" {
				t.Fatalf("unaccepted transport update: %v", err)
			}
		})
	}
	t.Run("mixed_transport_admission_and_retention", verifyPollingMixedTransportAdmissionAndRetention)
}
