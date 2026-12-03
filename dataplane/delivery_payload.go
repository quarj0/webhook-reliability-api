package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"regexp"
	"strings"
	"time"
	"unicode/utf8"
)

const deliveryPayloadHeadroom = 1024

var (
	errDeliveryPayloadContract = errors.New("invalid delivery payload contract")
	deliveryPathComponent      = regexp.MustCompile("^[A-Za-z_][A-Za-z0-9_]*$")
)

type deliveryPayloadContract struct {
	Format   string                     `json:"payload_format"`
	FieldMap map[string]json.RawMessage `json:"field_map"`
}

func contractPath(path string, maxDepth int) ([]string, bool) {
	parts := strings.Split(path, ".")
	if len(path) > 160 || len(parts) > maxDepth {
		return nil, false
	}
	for _, part := range parts {
		switch part {
		case "__proto__", "prototype", "constructor":
			return nil, false
		}
		if !deliveryPathComponent.MatchString(part) {
			return nil, false
		}
	}
	return parts, true
}

func contractSource(expr json.RawMessage) (string, json.RawMessage, bool) {
	var path string
	if len(expr) > 0 && expr[0] == '"' && json.Unmarshal(expr, &path) == nil {
		parts, ok := contractPath(path, 8)
		return path, nil, ok && (parts[0] == "payload" || path == "event.id" || path == "event.type" || path == "event.created_at")
	}
	if len(expr) == 0 || expr[0] != '{' {
		return "", nil, false
	}
	var raw map[string]json.RawMessage
	if json.Unmarshal(expr, &raw) != nil || len(raw) != 1 {
		return "", nil, false
	}
	literal := raw["const"]
	if len(literal) == 0 || literal[0] == '[' || literal[0] == '{' {
		return "", nil, false
	}
	if literal[0] == '"' {
		var value string
		if json.Unmarshal(literal, &value) != nil || utf8.RuneCountInString(value) > 255 {
			return "", nil, false
		}
	}
	return "", literal, true
}

func (c deliveryPayloadContract) valid() bool {
	switch c.Format {
	case "raw", "envelope":
		return len(c.FieldMap) == 0
	case "mapped":
		if len(c.FieldMap) < 1 || len(c.FieldMap) > 24 {
			return false
		}
		encoded, err := json.Marshal(c.FieldMap)
		if err != nil || len(encoded) > 4096 {
			return false
		}
		for dst, source := range c.FieldMap {
			if _, ok := contractPath(dst, 5); !ok {
				return false
			}
			if _, _, ok := contractSource(source); !ok {
				return false
			}
			for prefix := dst; strings.Contains(prefix, "."); {
				prefix = prefix[:strings.LastIndexByte(prefix, '.')]
				if _, conflict := c.FieldMap[prefix]; conflict {
					return false
				}
			}
		}
		return true
	default:
		return false
	}
}

func deliveryContractTime(t time.Time) string {
	t = t.UTC().Truncate(time.Microsecond)
	if t.Nanosecond() != 0 {
		return t.Format("2006-01-02T15:04:05.000000+00:00")
	}
	return t.Format("2006-01-02T15:04:05+00:00")
}

func deliveryContractJSON(content any) ([]byte, error) {
	var body bytes.Buffer
	enc := json.NewEncoder(&body)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(content); err != nil {
		return nil, err
	}
	return bytes.TrimSuffix(body.Bytes(), []byte("\n")), nil
}

func renderDeliveryPayload(job deliveryJob, contract deliveryPayloadContract) ([]byte, error) {
	if !contract.valid() || len(job.payload) > 2*maxPayload+deliveryPayloadHeadroom || !utf8.Valid(job.payload) {
		return nil, errDeliveryPayloadContract
	}
	var payload any
	decoder := json.NewDecoder(bytes.NewReader(job.payload))
	decoder.UseNumber()
	if decodeOne(decoder, &payload) != nil {
		return nil, errDeliveryPayloadContract
	}
	metadata := map[string]any{
		"id": job.id, "type": job.eventType, "created_at": deliveryContractTime(job.createdAt),
	}
	var output any
	switch contract.Format {
	case "envelope":
		metadata["data"] = payload
		output = metadata
	case "raw":
		output = payload
	case "mapped":
		available := map[string]any{"event": metadata, "payload": payload}
		mapped := make(map[string]any, len(contract.FieldMap))
		mappedValueBytes := 0
		for dst, expression := range contract.FieldMap {
			path, literal, _ := contractSource(expression)
			var value any
			if literal != nil {
				decoder := json.NewDecoder(bytes.NewReader(literal))
				decoder.UseNumber()
				if decodeOne(decoder, &value) != nil {
					return nil, errDeliveryPayloadContract
				}
			} else {
				value = available
				for _, name := range strings.Split(path, ".") {
					object, ok := value.(map[string]any)
					if !ok {
						value = nil
						break
					}
					value = object[name]
				}
			}
			encoded, err := deliveryContractJSON(value)
			mappedValueBytes += len(encoded)
			if err != nil || mappedValueBytes > maxPayload+deliveryPayloadHeadroom {
				return nil, errDeliveryPayloadContract
			}
			cursor := mapped
			parts := strings.Split(dst, ".")
			for _, name := range parts[:len(parts)-1] {
				next, ok := cursor[name].(map[string]any)
				if !ok {
					next = make(map[string]any)
					cursor[name] = next
				}
				cursor = next
			}
			cursor[parts[len(parts)-1]] = json.RawMessage(encoded)
		}
		output = mapped
	}
	body, err := deliveryContractJSON(output)
	if err != nil || len(body) > maxPayload+deliveryPayloadHeadroom {
		return nil, errDeliveryPayloadContract
	}
	return body, nil
}
