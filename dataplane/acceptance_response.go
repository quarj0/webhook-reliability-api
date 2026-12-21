package main

import (
	"encoding/json"
	"time"
)

// An initial acceptance already has everything needed for the public event
// response. The worker cannot see the job until the acceptance commits.
type newEventRecord struct {
	ID                  string            `json:"id"`
	Endpoint            string            `json:"endpoint"`
	Type                string            `json:"event_type"`
	Status              string            `json:"status"`
	CreditHoldExpiresAt *time.Time        `json:"credit_hold_expires_at,omitempty"`
	ReplayedFrom        *string           `json:"replayed_from"`
	Payload             json.RawMessage   `json:"payload"`
	IdempotencyKey      *string           `json:"idempotency_key"`
	AttemptCount        int               `json:"attempt_count"`
	LastError           string            `json:"last_error"`
	NextAttemptAt       *time.Time        `json:"next_attempt_at"`
	CreatedAt           time.Time         `json:"created_at"`
	DeliveredAt         *time.Time        `json:"delivered_at"`
	Attempts            []json.RawMessage `json:"attempts"`
}

func (e event) submissionRecord(key string) any {
	if e.detail != nil {
		return e.detail
	}
	if e.createdAt.IsZero() {
		// Payload retention may have removed the event. The receipt still
		// confirms its acceptance and preserves the original ID.
		return e
	}
	var idempotencyKey *string
	if key != "" {
		idempotencyKey = &key
	}
	return newEventRecord{
		ID: e.ID, Endpoint: e.Endpoint, Type: e.Type, Status: e.Status,
		ReplayedFrom: e.ReplayedFrom, Payload: e.payload, IdempotencyKey: idempotencyKey,
		CreatedAt: e.createdAt.UTC(), CreditHoldExpiresAt: e.CreditHoldExpiresAt, Attempts: []json.RawMessage{},
	}
}
