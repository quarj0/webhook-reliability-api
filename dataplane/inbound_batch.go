package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
	"unicode/utf8"
)

const (
	maxInboundBatch = 100
	// https://docs.gocardless.com/docs/partner-integrations/webhooks-for-partners
	maxGoCardlessInboundBatch = 250
)

func inboundBatchLimit(provider string) int {
	if provider == "gocardless" {
		return maxGoCardlessInboundBatch
	}
	return maxInboundBatch
}

func isInboundBatchProvider(provider string) bool {
	switch provider {
	case "gocardless", "hubspot", "okta":
		return true
	default:
		return false
	}
}

func parseInboundBatch(src inboundSource, body []byte) ([]inboundMessage, error) {
	invalid := errors.New("invalid inbound event batch")
	if !utf8.Valid(body) {
		return nil, invalid
	}
	var budgetErr error
	if _, err := storedRawJSONBytes(body); err != nil {
		if !errors.Is(err, errStoredPayloadBudget) {
			return nil, err
		}
		budgetErr = err
	}
	var events []json.RawMessage
	switch src.Provider {
	case "hubspot":
		if json.Unmarshal(body, &events) != nil {
			return nil, invalid
		}
	case "gocardless":
		var envelope struct{ Events []json.RawMessage }
		if json.Unmarshal(body, &envelope) != nil {
			return nil, invalid
		}
		events = envelope.Events
	case "okta":
		var envelope struct {
			Data struct{ Events []json.RawMessage }
		}
		if json.Unmarshal(body, &envelope) != nil {
			return nil, invalid
		}
		events = envelope.Data.Events
	default:
		return nil, invalid
	}
	if len(events) == 0 || len(events) > inboundBatchLimit(src.Provider) {
		return nil, invalid
	}
	messages := make([]inboundMessage, 0, len(events))
	for _, raw := range events {
		var record map[string]any
		decoder := json.NewDecoder(bytes.NewReader(raw))
		decoder.UseNumber()
		if decoder.Decode(&record) != nil || record == nil {
			return nil, invalid
		}
		var fields map[string]json.RawMessage
		if json.Unmarshal(raw, &fields) != nil {
			return nil, invalid
		}
		msg := inboundMessage{Body: raw}
		switch src.Provider {
		case "gocardless":
			resource := signedStringAt(fields, "resource_type")
			action := signedStringAt(fields, "action")
			if resource == "" || action == "" {
				return nil, invalid
			}
			msg.Key = signedStringAt(fields, "id")
			msg.Type = resource + "." + action
		case "okta":
			msg.Key = signedStringAt(fields, "uuid")
			msg.Type = signedStringAt(fields, "eventType")
		case "hubspot":
			msg.Type = signedStringAt(fields, "subscriptionType")
			// HubSpot's eventId is not globally unique. Fingerprint the
			// whole event, excluding only its retry counter.
			delete(record, "attemptNumber")
		}
		canonical, err := json.Marshal(record)
		if err != nil {
			return nil, invalid
		}
		msg.Fingerprint = sha256.Sum256(canonical)
		if src.Provider == "hubspot" {
			msg.Key = hex.EncodeToString(msg.Fingerprint[:])
		}
		if msg.Key == "" || len(msg.Key) > 255 || strings.ContainsRune(msg.Key, 0) {
			return nil, invalid
		}
		msg, err = routeInboundMessage(src, msg, fields)
		if err != nil {
			if !errors.Is(err, errStoredPayloadBudget) {
				return nil, err
			}
			budgetErr = err
		}
		messages = append(messages, msg)
	}
	if budgetErr == nil {
		if err := validateStoredInboundWork(messages); err != nil {
			if !errors.Is(err, errStoredPayloadBudget) {
				return nil, err
			}
			budgetErr = err
		}
	}
	// Even if admission is denied, all canonical signed identities are
	// present for an all-or-nothing historical duplicate confirmation.
	return messages, budgetErr
}
