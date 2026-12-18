package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"regexp"
	"strconv"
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
		// Measure the typed contract rather than the raw spelling. JSONB
		// expands exponents and normalizes escapes before a retry reads it.
		canonical := make(map[string]any, len(c.FieldMap))
		for dst, source := range c.FieldMap {
			if _, ok := contractPath(dst, 5); !ok {
				return false
			}
			path, literal, ok := contractSource(source)
			if !ok {
				return false
			}
			if literal == nil {
				canonical[dst] = path
			} else {
				var value any
				decoder := json.NewDecoder(bytes.NewReader(literal))
				decoder.UseNumber()
				if decodeOne(decoder, &value) != nil {
					return false
				}
				value, err := normalizeDeliveryNumbers(value)
				if err != nil {
					return false
				}
				canonical[dst] = map[string]any{"const": value}
			}
			for prefix := dst; strings.Contains(prefix, "."); {
				prefix = prefix[:strings.LastIndexByte(prefix, '.')]
				if _, conflict := c.FieldMap[prefix]; conflict {
					return false
				}
			}
		}
		encoded, err := json.Marshal(canonical)
		return err == nil && len(encoded) <= 4096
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

// Normalize equivalent decimal spellings independently of the JSONB storage
// round trip, without converting to float64 or expanding large exponents.
func canonicalDeliveryNumber(value json.Number) (json.Number, error) {
	text := string(value)
	if text == "" {
		return "", errDeliveryPayloadContract
	}
	sign := ""
	if text[0] == '-' {
		sign, text = "-", text[1:]
	}
	exp := 0
	if i := strings.IndexAny(text, "eE"); i >= 0 {
		parsed, err := strconv.ParseInt(text[i+1:], 10, 32)
		if err != nil {
			return "", errDeliveryPayloadContract
		}
		exp, text = int(parsed), text[:i]
	}
	if i := strings.IndexByte(text, '.'); i >= 0 {
		exp -= len(text) - i - 1
		text = text[:i] + text[i+1:]
	}
	text = strings.TrimLeft(text, "0")
	if text == "" {
		return "0", nil
	}
	trimmed := strings.TrimRight(text, "0")
	exp += len(text) - len(trimmed)
	decimal := len(trimmed) + exp
	// PostgreSQL numeric has finite digit/scale limits.
	if decimal > 131072 || exp < -16383 {
		return "", errDeliveryPayloadContract
	}
	switch {
	case decimal > 0 && decimal <= 21:
		if decimal >= len(trimmed) {
			return json.Number(sign + trimmed + strings.Repeat("0", decimal-len(trimmed))), nil
		}
		return json.Number(sign + trimmed[:decimal] + "." + trimmed[decimal:]), nil
	case decimal <= 0 && decimal > -6:
		return json.Number(sign + "0." + strings.Repeat("0", -decimal) + trimmed), nil
	default:
		head := trimmed[:1]
		if len(trimmed) > 1 {
			head += "." + trimmed[1:]
		}
		return json.Number(sign + head + "e" + strconv.Itoa(decimal-1)), nil
	}
}

func normalizeDeliveryNumbers(value any) (any, error) {
	switch values := value.(type) {
	case json.Number:
		return canonicalDeliveryNumber(values)
	case map[string]any:
		for key, item := range values {
			normalized, err := normalizeDeliveryNumbers(item)
			if err != nil {
				return nil, err
			}
			values[key] = normalized
		}
	case []any:
		for i, item := range values {
			normalized, err := normalizeDeliveryNumbers(item)
			if err != nil {
				return nil, err
			}
			values[i] = normalized
		}
	}
	return value, nil
}

// Decode a stored JSONB value into its bounded compact representation. PostgreSQL
// expands numeric exponents when sending JSONB; that spelling is not the delivery
// size. Check the budget incrementally rather than building an unbounded tree.
func readCompactDeliveryPayload(raw []byte) (any, error) {
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	remaining := maxPayload + deliveryPayloadHeadroom
	consume := func(n int) error {
		remaining -= n
		if remaining < 0 {
			return errDeliveryPayloadContract
		}
		return nil
	}
	var read func(int) (any, error)
	read = func(depth int) (any, error) {
		if depth > 10_000 { // Match encoding/json's normal nesting limit.
			return nil, errDeliveryPayloadContract
		}
		token, err := decoder.Token()
		if err != nil {
			return nil, errDeliveryPayloadContract
		}
		switch value := token.(type) {
		case json.Number:
			number, err := canonicalDeliveryNumber(value)
			if err != nil {
				return nil, err
			}
			return number, consume(len(number))
		case json.Delim:
			if err := consume(2); err != nil { // opening and closing delimiters
				return nil, err
			}
			switch value {
			case '{':
				object := map[string]any{}
				for i := 0; decoder.More(); i++ {
					key, err := decoder.Token()
					name, ok := key.(string)
					if err != nil || !ok {
						return nil, errDeliveryPayloadContract
					}
					encoded, err := deliveryContractJSON(name)
					if err != nil || consume(len(encoded)+1) != nil || (i > 0 && consume(1) != nil) {
						return nil, errDeliveryPayloadContract
					}
					child, err := read(depth + 1)
					if err != nil {
						return nil, err
					}
					object[name] = child
				}
				if end, err := decoder.Token(); err != nil || end != json.Delim('}') {
					return nil, errDeliveryPayloadContract
				}
				return object, nil
			case '[':
				items := []any{}
				for i := 0; decoder.More(); i++ {
					if i > 0 && consume(1) != nil {
						return nil, errDeliveryPayloadContract
					}
					child, err := read(depth + 1)
					if err != nil {
						return nil, err
					}
					items = append(items, child)
				}
				if end, err := decoder.Token(); err != nil || end != json.Delim(']') {
					return nil, errDeliveryPayloadContract
				}
				return items, nil
			}
			return nil, errDeliveryPayloadContract
		default:
			encoded, err := deliveryContractJSON(value)
			if err != nil {
				return nil, errDeliveryPayloadContract
			}
			return value, consume(len(encoded))
		}
	}
	value, err := read(0)
	if err != nil {
		return nil, err
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return nil, errDeliveryPayloadContract
	}
	return value, nil
}

func renderDeliveryPayload(job deliveryJob, contract deliveryPayloadContract) ([]byte, error) {
	if !contract.valid() || !utf8.Valid(job.payload) {
		return nil, errDeliveryPayloadContract
	}
	payload, err := readCompactDeliveryPayload(job.payload)
	if err != nil {
		return nil, err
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
				value, err = normalizeDeliveryNumbers(value)
				if err != nil {
					return nil, err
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
