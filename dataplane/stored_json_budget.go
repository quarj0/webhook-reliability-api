package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
)

// JSONB's wire representation expands scientific numeric notation. A compact
// legal 256 KiB request can otherwise create a much larger history/worker read.
// Keep four times the public compact payload limit as bounded storage headroom;
// this still permits legitimate large PostgreSQL numerics without expanding them
// in Go. This is a safety bound, not a change to the compact payload limit.
const maxStoredPayload = 4 * maxPayload
const maxStoredInboundWork = (maxFanout + 1) * maxStoredPayload
const maxStoredPayloadDepth = 128

var errStoredPayloadBudget = errors.New("payload exceeds safe stored JSON size")

func storedNumberWidth(number json.Number) (int64, error) {
	text := string(number)
	negative := strings.HasPrefix(text, "-")
	if negative {
		text = text[1:]
	}
	exponent := int64(0)
	if i := strings.IndexAny(text, "eE"); i >= 0 {
		var err error
		exponent, err = strconv.ParseInt(text[i+1:], 10, 32)
		if err != nil {
			return 0, errStoredPayloadBudget
		}
		text = text[:i]
	}
	integerDigits, fractionDigits := int64(len(text)), int64(0)
	if i := strings.IndexByte(text, '.'); i >= 0 {
		integerDigits, fractionDigits = int64(i), int64(len(text)-i-1)
	}
	// Bound against PostgreSQL's numeric precision/scale without allocating
	// strings of zeros or converting to floating point.
	integerWidth := max(int64(1), integerDigits+exponent)
	scale := max(int64(0), fractionDigits-exponent)
	if integerWidth > 131072 || scale > 16383 {
		return 0, errStoredPayloadBudget
	}
	width := integerWidth
	if scale > 0 {
		width += 1 + scale
	}
	if negative {
		width++
	}
	return width, nil
}

func storedJSONBytes(value any, rawBytes int) (int, error) {
	budget := int64(rawBytes)
	var visit func(any, int) error
	visit = func(item any, depth int) error {
		if depth > maxStoredPayloadDepth {
			return errStoredPayloadBudget
		}
		switch v := item.(type) {
		case json.Number:
			width, err := storedNumberWidth(v)
			if err != nil {
				return err
			}
			budget += max(int64(0), width-int64(len(v)))
		case []any:
			// PostgreSQL JSONB output adds whitespace to the compact spelling.
			budget += int64(len(v))
			if budget > maxStoredPayload {
				return errStoredPayloadBudget
			}
			for _, child := range v {
				if err := visit(child, depth+1); err != nil {
					return err
				}
			}
		case map[string]any:
			budget += 2 * int64(len(v))
			if budget > maxStoredPayload {
				return errStoredPayloadBudget
			}
			for _, child := range v {
				if err := visit(child, depth+1); err != nil {
					return err
				}
			}
		}
		if budget > maxStoredPayload {
			return errStoredPayloadBudget
		}
		return nil
	}
	if err := visit(value, 0); err != nil {
		return 0, err
	}
	return int(budget), nil
}

func storedRawJSONBytes(raw []byte) (int, error) {
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var value any
	if err := decodeOne(decoder, &value); err != nil {
		return 0, err
	}
	return storedJSONBytes(value, len(raw))
}

// Bound the total JSONB materialization of an inbound batch, including the
// source receipt and every routed copy, before opening a write transaction.
// Reference routes have at most one destination resolved in that transaction.
func validateStoredInboundWork(messages []inboundMessage) error {
	total := 0
	for _, msg := range messages {
		bodyBytes, err := storedRawJSONBytes(msg.Body)
		if err != nil {
			return err
		}
		total += bodyBytes
		for _, id := range msg.Destinations {
			size := bodyBytes
			if raw, ok := msg.Transformed[id]; ok {
				size, err = storedRawJSONBytes(raw)
				if err != nil {
					return err
				}
			}
			total += size
			if total > maxStoredInboundWork {
				return errStoredPayloadBudget
			}
		}
	}
	if total > maxStoredInboundWork {
		return errStoredPayloadBudget
	}
	return nil
}
