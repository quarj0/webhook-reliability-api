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

func (a api) commitIntake(w http.ResponseWriter, r *http.Request, digest [32]byte, scope, idempotency string, items []delivery) ([]event, int) {
	items, err := normalizeDeliveries(items)
	if err != nil {
		writeError(w, http.StatusBadRequest, err.Error())
		return nil, 0
	}
	raw, err := json.Marshal(items)
	if err != nil {
		writeError(w, http.StatusBadRequest, "invalid event data")
		return nil, 0
	}
	accepted, duplicate, err := a.writes.accept(r.Context(), digest, acceptance{
		Scope: scope, Key: idempotency, Fingerprint: sha256.Sum256(raw), Deliveries: items,
	})
	if err != nil {
		writeStoreError(w, err)
		return nil, 0
	}
	if duplicate {
		return accepted, http.StatusOK
	}
	return accepted, http.StatusCreated
}
