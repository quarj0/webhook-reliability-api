package main

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
)

type productionInboundItem struct {
	Key          string     `json:"key"`
	Type         string     `json:"event_type"`
	Fingerprint  string     `json:"fingerprint"`
	Deliveries   []delivery `json:"deliveries"`
}

// The source lookup returns ciphertext only. This capability is computed
// after authenticated decryption, and this method is called only after the
// raw provider signature and route conditions have passed in receive().
func (s postgresStore) acceptProductionInbound(ctx context.Context, source inboundSource, messages []inboundMessage) ([]inboundResult, error) {
	if len(source.commitProof) != 32 || source.activation == "" {
		return nil, errDestination
	}
	items := make([]productionInboundItem, len(messages))
	for i, msg := range messages {
		deliveries := make([]delivery, 0, len(msg.Destinations))
		for _, id := range msg.Destinations {
			deliveries = append(deliveries, delivery{Endpoint: id, Type: msg.Type, Payload: msg.payloadFor(id)})
		}
		items[i] = productionInboundItem{msg.Key, msg.Type, hex.EncodeToString(msg.Fingerprint[:]), deliveries}
	}
	payload, err := json.Marshal(items)
	if err != nil {
		return nil, err
	}
	var raw json.RawMessage
	if err := s.db.QueryRow(ctx, `SELECT hookstride_data.api_accept_inbound($1::text::uuid,$2::text::uuid,$3,$4)`,
		source.ID, source.activation, source.commitProof, payload).Scan(&raw); err != nil {
		return nil, productionAcceptanceError(err)
	}
	var results []inboundResult
	if err := json.Unmarshal(raw, &results); err != nil {
		return nil, err
	}
	if len(results) != len(messages) {
		return nil, errors.New("incomplete production inbound acceptance")
	}
	return results, nil
}
