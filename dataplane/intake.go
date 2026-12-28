package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"unicode/utf8"
)

func authorizeIntake(w http.ResponseWriter, r *http.Request, requireKey bool) ([32]byte, string, bool) {
	key, ok := keyDigest(r)
	if !ok {
		w.Header().Set("WWW-Authenticate", "Bearer")
		writeError(w, http.StatusUnauthorized, "invalid API key")
		return [32]byte{}, "", false
	}
	idempotency := strings.TrimSpace(r.Header.Get("Idempotency-Key"))
	if len(r.Header.Values("Idempotency-Key")) > 1 || !utf8.ValidString(idempotency) ||
		utf8.RuneCountInString(idempotency) > 255 || (requireKey && idempotency == "") {
		writeError(w, http.StatusBadRequest, "invalid or missing Idempotency-Key")
		return [32]byte{}, "", false
	}
	return key, idempotency, true
}

// Old installed SDKs accept only HTTP 200/201. Never give such a
// producer an ambiguous success or a hidden hold. New clients opt into the
// explicit 202 receipt contract on each outbound send.
func understandsCreditHold(r *http.Request) bool {
	values := r.Header.Values("X-Hookstride-Accept-Held-Events")
	return len(values) == 1 && values[0] == "1"
}

func decodeIntake(w http.ResponseWriter, r *http.Request, limit int64, dst any) bool {
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, limit))
	decoder.DisallowUnknownFields()
	if err := decodeOne(decoder, dst); err != nil {
		var tooLarge *http.MaxBytesError
		if errors.As(err, &tooLarge) {
			writeError(w, http.StatusRequestEntityTooLarge, "request body is too large")
		} else {
			writeError(w, http.StatusBadRequest, err.Error())
		}
		return false
	}
	return true
}

func decodeOne(d *json.Decoder, dst any) error {
	err := d.Decode(dst)
	if err == nil {
		err = d.Decode(new(any))
		if errors.Is(err, io.EOF) {
			return nil
		}
	}
	var tooLarge *http.MaxBytesError
	if errors.As(err, &tooLarge) {
		return tooLarge
	}
	return errors.New("expected one JSON request matching the event schema")
}

func (a api) commitIntake(w http.ResponseWriter, r *http.Request, digest [32]byte, input acceptance) ([]event, int) {
	origin := rawOutboundJSON
	if input.DestinationTest {
		origin = rawGeneratedTest
	}
	// Measure before normalizeDeliveries overwrites the original RawMessage.
	// No old policy decision, fingerprint or response depends on this sidecar.
	sizes := measureOutboundPayloads(input.Deliveries, origin)
	// Only a dedicated versioned adapter needs the original transient JSON;
	// ordinary runtime writes retain the numeric sidecar only.
	if _, needed := a.writes.(interface{ requiresVersionedRawEvidence() }); needed {
		input.rawWirePayloads = make(map[string]string, len(input.Deliveries))
		for _, item := range input.Deliveries {
			input.rawWirePayloads[strings.ToLower(item.Endpoint)] = string(item.Payload)
		}
	}
	items, err := normalizeDeliveries(input.Deliveries)
	if err != nil {
		writeError(w, http.StatusBadRequest, err.Error())
		return nil, 0
	}
	input.Deliveries = items
	input.rawPayloadSizes = sizes
	input.AllowCreditHold = understandsCreditHold(r)
	if input.Key != "" {
		raw, err := json.Marshal(items)
		if err != nil {
			writeError(w, http.StatusBadRequest, "invalid event data")
			return nil, 0
		}
		input.Fingerprint = sha256.Sum256(raw)
	}
	accepted, duplicate, err := a.writes.accept(r.Context(), digest, input)
	if err != nil {
		writeStoreError(w, err)
		return nil, 0
	}
	if duplicate {
		return accepted, http.StatusOK
	}
	if hasCreditHold(accepted) {
		return accepted, http.StatusAccepted
	}
	return accepted, http.StatusCreated
}
