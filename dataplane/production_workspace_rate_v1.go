package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

// Dormant restricted traffic adapter. The serving router does not call it
// until its complete authority inventory, publisher, and mixed-version
// rollout have been independently commissioned. It never debits credits.
func (s postgresStore) takeProductionWorkspaceEvents(ctx context.Context, digest [32]byte, project string, count int) (int, error) {
	if !s.productionAPI() || !uuidPattern.MatchString(project) || count < 1 || count > maxFanout {
		return 0, errAuthorization
	}
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	var delay int
	err := s.db.QueryRow(ctx, "SELECT hookstride_data.api_take_workspace_events_v1($1,$2::uuid,$3)",
		digest[:], project, count).Scan(&delay)
	var failure *pgconn.PgError
	if errors.As(err, &failure) && failure.Code == "HSA01" {
		return 0, errAuthorization
	}
	if err != nil || delay < 0 {
		return 0, errors.New("workspace traffic authority unavailable")
	}
	return delay, nil
}
