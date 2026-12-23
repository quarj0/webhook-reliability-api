package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"regexp"
	"sort"
	"strings"
	"unicode/utf8"
)

const maxPayload = 256 * 1024

var uuidPattern = regexp.MustCompile(`^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$`)

func normalizeDeliveries(items []delivery) ([]delivery, error) {
	seen := make(map[string]struct{}, len(items))
	var budgetErr error
	for i := range items {
		item := &items[i]
		if !uuidPattern.MatchString(item.Endpoint) {
			return nil, errors.New("invalid destination ID")
		}
		item.Endpoint = strings.ToLower(item.Endpoint)
		if _, duplicate := seen[item.Endpoint]; duplicate {
			return nil, errors.New("destination IDs must be unique")
		}
		seen[item.Endpoint] = struct{}{}
		if len(item.Type) == 0 || len(item.Type) > 160 ||
			strings.ContainsFunc(item.Type, func(r rune) bool { return r < 32 || r > 126 }) {
			return nil, errors.New("event_type must contain 1 to 160 printable ASCII characters")
		}
		payload, err := canonicalPayload(item.Payload)
		if err != nil {
			if !errors.Is(err, errStoredPayloadBudget) {
				return nil, err
			}
			budgetErr = err
		}
		item.Payload = payload
	}
	sort.Slice(items, func(i, j int) bool { return items[i].Endpoint < items[j].Endpoint })
	return items, budgetErr
}

func canonicalPayload(raw json.RawMessage) (json.RawMessage, error) {
	if len(raw) == 0 || !utf8.Valid(raw) {
		return nil, errors.New("payload is required and must contain valid UTF-8 JSON")
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var value any
	if err := d.Decode(&value); err != nil {
		return nil, errors.New("payload must be valid JSON")
	}
	buffer := new(bytes.Buffer)
	encoder := json.NewEncoder(buffer)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(value); err != nil {
		return nil, errors.New("payload must be valid JSON")
	}
	data := bytes.TrimSuffix(buffer.Bytes(), []byte("\n"))
	if len(data) > maxPayload {
		return nil, errors.New("payload is too large")
	}
	if _, err := storedJSONBytes(value, len(data)); err != nil {
		// Keep only compact canonical bytes for an exact, read-only lookup
		// of a pre-budget receipt. Error callers must never admit these.
		return data, err
	}
	return data, nil
}
