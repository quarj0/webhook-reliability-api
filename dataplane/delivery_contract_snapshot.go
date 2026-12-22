package main

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/jackc/pgx/v5"
)

type frozenDeliveryContract struct {
	// A nil contract explicitly freezes the original Go envelope.
	Contract *deliveryPayloadContract `json:"contract"`
	AuthMode string                   `json:"auth_mode"`
}

var errDeliveryLeaseExpired = errors.New("delivery lease expired")

func (s postgresStore) freezeDeliveryContract(ctx context.Context, job deliveryJob, target deliveryTarget) (frozenDeliveryContract, error) {
	if len(job.payloadContractSnapshot) != 0 {
		return readFrozenDeliveryContract(job.payloadContractSnapshot)
	}
	var candidate frozenDeliveryContract
	if target.payloadContract == nil {
		if job.receiverGeneration == 0 {
			return candidate, nil
		}
		if target.authMode != "" && target.authMode != "signed" {
			return candidate, errDeliveryPayloadContract
		}
		// New receiver-bound jobs explicitly freeze the canonical default
		// envelope too. No later disposition must infer an old wire body.
	} else {
		candidate = frozenDeliveryContract{Contract: target.payloadContract, AuthMode: target.authMode}
	}
	if job.attempt > 1 || job.reclaimed {
		// A job attempted before this capability may already exist at the
		// receiver. Never switch such a delivery to a different representation.
		candidate = frozenDeliveryContract{}
	}
	raw, err := json.Marshal(candidate)
	if err != nil {
		return frozenDeliveryContract{}, err
	}
	var snapshot json.RawMessage
	err = s.db.QueryRow(ctx, `
		UPDATE hookstride_data.delivery_outbox
		SET payload_contract_snapshot = COALESCE(payload_contract_snapshot, $3::jsonb)
		WHERE event_id = $1::uuid AND lease_token = $2::uuid AND available_at > clock_timestamp()
		RETURNING payload_contract_snapshot`, job.id, job.lease, raw).Scan(&snapshot)
	if errors.Is(err, pgx.ErrNoRows) {
		return frozenDeliveryContract{}, errDeliveryLeaseExpired
	}
	if err != nil {
		return frozenDeliveryContract{}, err
	}
	return readFrozenDeliveryContract(snapshot)
}

func readFrozenDeliveryContract(raw json.RawMessage) (frozenDeliveryContract, error) {
	var fields map[string]json.RawMessage
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 2 || len(fields["contract"]) == 0 || len(fields["auth_mode"]) == 0 {
		return frozenDeliveryContract{}, errDeliveryPayloadContract
	}
	var snapshot frozenDeliveryContract
	if json.Unmarshal(raw, &snapshot) != nil || (snapshot.Contract != nil && !snapshot.Contract.valid()) ||
		(snapshot.Contract == nil && snapshot.AuthMode != "") ||
		(snapshot.Contract != nil && snapshot.AuthMode != "signed" && snapshot.AuthMode != "bearer" && snapshot.AuthMode != "api_key") {
		return frozenDeliveryContract{}, errDeliveryPayloadContract
	}
	return snapshot, nil
}

func validDeliveryAuth(mode, credential string) bool {
	switch mode {
	case "signed":
		return credential == ""
	case "bearer", "api_key":
		if len(credential) < 1 || len(credential) > 512 {
			return false
		}
		for _, c := range credential {
			if c < 33 || c > 126 {
				return false
			}
		}
		return true
	default:
		return false
	}
}
