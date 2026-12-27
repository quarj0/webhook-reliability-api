package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

// The current review-only worker is invoked by the actual restricted-role
// fixture. Normal process startup/commissioning is a separate reviewed gate.
type versionedHoldSweepResult struct {
	Released int
	Expired  int
	Deferred int
}

type versionedHoldScope struct {
	id      string
	project string
}

// Bounded separate expiry and release passes; no database locks across calls,
// no unbounded batches, network operations or uncertain send retries.
func sweepVersionedHolds(ctx context.Context, db *pgxpool.Pool, target, manifest string,
	limit int,
) (versionedHoldSweepResult, error) {
	var result versionedHoldSweepResult
	if db == nil || !uuidPattern.MatchString(target) || len(manifest) != 64 || limit < 1 || limit > 100 {
		return result, errors.New("invalid versioned hold sweep scope")
	}
	heartbeatCtx, heartbeatCancel := context.WithTimeout(ctx, 5*time.Second)
	var deadline time.Time
	err := db.QueryRow(heartbeatCtx, "SELECT hookstride_data.event_plan_hold_heartbeat($1::uuid,$2)",
		target, manifest).Scan(&deadline)
	heartbeatCancel()
	if err != nil || !deadline.After(time.Now()) {
		return result, errors.New("versioned hold worker heartbeat unavailable")
	}
	for _, expired := range []bool{true, false} {
		readCtx, readCancel := context.WithTimeout(ctx, 5*time.Second)
		rows, err := db.Query(readCtx, `
		    SELECT hold_id::text,project_id::text FROM hookstride_data.event_plan_due_holds(
		        $1::uuid,$2,$3,$4)`, target, manifest, limit, expired)
		if err != nil {
			readCancel()
			return result, errors.New("versioned hold discovery unavailable")
		}
		scopes := make([]versionedHoldScope, 0, limit)
		for rows.Next() {
			var scope versionedHoldScope
			if err := rows.Scan(&scope.id, &scope.project); err != nil ||
				!uuidPattern.MatchString(scope.id) || !uuidPattern.MatchString(scope.project) ||
				len(scopes) >= limit {
				rows.Close()
				readCancel()
				return result, errors.New("invalid versioned hold discovery result")
			}
			scopes = append(scopes, scope)
		}
		err = rows.Err()
		rows.Close()
		readCancel()
		if err != nil {
			return result, errors.New("versioned hold discovery incomplete")
		}
		for _, scope := range scopes {
			processCtx, processCancel := context.WithTimeout(ctx, 5*time.Second)
			var state string
			err := db.QueryRow(processCtx, `SELECT hookstride_data.process_event_plan_hold(
			    $1::uuid,$2::uuid,$3)`, scope.project, scope.id, !expired).Scan(&state)
			processCancel()
			if err == nil {
				switch state {
				case "released":
					result.Released++
				case "expired":
					result.Expired++
				case "held":
					result.Deferred++
				default:
					return result, errors.New("invalid versioned hold transition")
				}
				continue
			}
			var pgErr *pgconn.PgError
			if !errors.As(err, &pgErr) ||
				(pgErr.Code != "HS429" && pgErr.Code != "HSB02" && pgErr.Code != "55P03") {
				// Uncertain transport failures are not replayed in this cycle.
				return result, errors.New("versioned hold processing unavailable")
			}
			if !expired {
				deferCtx, deferCancel := context.WithTimeout(ctx, 5*time.Second)
				_, err = db.Exec(deferCtx, `SELECT hookstride_data.event_plan_defer_hold(
				    $1::uuid,$2::uuid)`, scope.project, scope.id)
				deferCancel()
				if err != nil {
					return result, errors.New("versioned hold backoff unavailable")
				}
			}
			result.Deferred++
		}
	}
	return result, nil
}
