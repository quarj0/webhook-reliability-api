package main

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

func (s postgresStore) productionAPI() bool {
	return s.db != nil && s.db.Config().ConnConfig.User == productionAPILogin
}

func productionAcceptanceError(err error) error {
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) {
		switch pgErr.Code {
		case "HSA01":
			return errAuthorization
		case "HSA02":
			return errDestination
		case "HSA03":
			return errConflict
		case "HSA04":
			return errNotFound
		case "HSA05":
			return errNotReplayable
		case "HS429":
			return errQuota
		}
	}
	return err
}

func (s postgresStore) acceptProduction(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	var items []byte
	var err error
	if input.ReplayedFrom == "" {
		items, err = json.Marshal(input.Deliveries)
		if err != nil {
			return nil, false, err
		}
	}
	var replay *string
	if input.ReplayedFrom != "" {
		replay = &input.ReplayedFrom
	}
	var result, detail, payload json.RawMessage
	var created *time.Time
	var duplicate bool
	err = s.db.QueryRow(ctx, `SELECT result,duplicate,detail,accepted_at,accepted_payload
		FROM hookstride_data.api_accept_events($1,$2,$3,$4,$5::text::uuid,$6)`,
		key[:], input.Key, input.Fingerprint[:], items, replay, input.WithDetail,
	).Scan(&result, &duplicate, &detail, &created, &payload)
	if err != nil {
		return nil, false, productionAcceptanceError(err)
	}
	var events []event
	if err := json.Unmarshal(result, &events); err != nil {
		return nil, false, err
	}
	if len(events) == 0 {
		return nil, false, errors.New("empty production acceptance")
	}
	if input.WithDetail && len(events) == 1 {
		events[0].detail = detail
		if created != nil {
			events[0].createdAt = *created
			events[0].payload = payload
		}
	}
	return events, duplicate, nil
}

func (s postgresStore) takeProductionAdmission(ctx context.Context, digest [32]byte, scope, project string) (bool, error) {
	var allowed bool
	err := s.db.QueryRow(ctx, `SELECT hookstride_data.api_take_admission($1,$2,$3::text::uuid)`,
		digest[:],scope,project).Scan(&allowed)
	return allowed, productionAcceptanceError(err)
}

func (s postgresStore) takeProductionSourceAdmission(ctx context.Context, source inboundSource) (bool, error) {
	if len(source.commitProof) != 32 || source.activation == "" {
		return false, errDestination
	}
	var allowed bool
	err := s.db.QueryRow(ctx, `SELECT hookstride_data.api_take_source_admission($1::text::uuid,$2::text::uuid,$3::text::uuid,$4)`,
		source.ID, source.activation, source.Project, source.commitProof).Scan(&allowed)
	return allowed, productionAcceptanceError(err)
}
