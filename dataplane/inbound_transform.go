package main

import (
	"encoding/json"
	"errors"
	"strings"
	"unicode/utf8"
)

// Each selected top-level field is copied to its output name. No executable
// code, network access, type coercion or secret interpolation is supported.
type payloadField struct {
	From string `json:"from"`
	To   string `json:"to"`
}

func validPayloadFieldName(name string) bool {
	return len(name) > 0 && len(name) <= 128 && utf8.ValidString(name) && !strings.ContainsRune(name, 0)
}

func validInboundTransforms(source inboundSource) bool {
	if len(source.Transforms) > maxFanout {
		return false
	}
	destinations := make(map[string]bool, len(source.Routes))
	for _, route := range source.Routes {
		destinations[strings.ToLower(route.Destination)] = true
	}
	for id, fields := range source.Transforms {
		if !destinations[id] || id != strings.ToLower(id) || !uuidPattern.MatchString(id) || len(fields) == 0 || len(fields) > 32 {
			return false
		}
		seenFrom, seenTo := map[string]bool{}, map[string]bool{}
		for _, field := range fields {
			if !validPayloadFieldName(field.From) || !validPayloadFieldName(field.To) || seenFrom[field.From] || seenTo[field.To] {
				return false
			}
			seenFrom[field.From], seenTo[field.To] = true, true
		}
	}
	return true
}

func projectInboundPayload(data map[string]json.RawMessage, fields []payloadField) ([]byte, error) {
	out := make(map[string]json.RawMessage, len(fields))
	for _, field := range fields {
		if value, ok := data[field.From]; ok {
			out[field.To] = value
		}
	}
	// Marshal deterministically; preserve JSON types and explicit null values.
	body, err := json.Marshal(out)
	if err != nil || len(body) > maxPayload {
		return nil, errors.New("transformed payload exceeds supported limits")
	}
	return body, nil
}

func (m inboundMessage) payloadFor(destination string) []byte {
	if body, ok := m.Transformed[destination]; ok {
		return body
	}
	return m.Body
}
