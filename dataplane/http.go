package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"sort"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/jackc/pgx/v5/pgconn"
)

const (
	maxPayload = 256 * 1024
	maxFanout  = 25
)

var uuidPattern = regexp.MustCompile(`^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$`)

type ingressStore interface {
	accept(context.Context, [32]byte, acceptance) ([]event, bool, error)
	lookup(context.Context, [32]byte, string) (event, error)
}

type api struct {
	writes ingressStore
	reads  ingressStore
}

type fanoutRequest struct {
	Endpoints  []string        `json:"endpoints"`
	Type       string          `json:"event_type"`
	Payload    json.RawMessage `json:"payload"`
	Deliveries []delivery      `json:"deliveries"`
}

func (a api) routes() http.Handler {
	mux := http.NewServeMux()
	singles := make(chan struct{}, 128)
	fanouts := make(chan struct{}, 8)
	reads := make(chan struct{}, 32)
	mux.HandleFunc("GET /health/{$}", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})
	mux.HandleFunc("POST /api/v1/events/{$}", bounded(singles, a.accept(false)))
	mux.HandleFunc("POST /api/v1/events/fanout/{$}", bounded(fanouts, a.accept(true)))
	mux.HandleFunc("GET /api/v1/events/{id}/{$}", bounded(reads, a.lookup))
	return mux
}

func bounded(slots chan struct{}, next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			w.Header().Set("Retry-After", "1")
			writeError(w, http.StatusServiceUnavailable, "service is busy")
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
		defer cancel()
		next(w, r.WithContext(ctx))
	}
}

func keyDigest(r *http.Request) ([32]byte, bool) {
	scheme, token, present := strings.Cut(r.Header.Get("Authorization"), " ")
	if !present || !strings.EqualFold(scheme, "Bearer") || len(token) > 256 ||
		!strings.HasPrefix(token, "whrk_") || strings.ContainsAny(token, " \t\r\n") {
		return [32]byte{}, false
	}
	return sha256.Sum256([]byte(token)), true
}

func (a api) accept(fanout bool) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		key, ok := keyDigest(r)
		if !ok {
			w.Header().Set("WWW-Authenticate", "Bearer")
			writeError(w, http.StatusUnauthorized, "invalid API key")
			return
		}
		idempotency := strings.TrimSpace(r.Header.Get("Idempotency-Key"))
		if len(r.Header.Values("Idempotency-Key")) > 1 || !utf8.ValidString(idempotency) ||
			utf8.RuneCountInString(idempotency) > 255 || (fanout && idempotency == "") {
			writeError(w, http.StatusBadRequest, "invalid or missing Idempotency-Key")
			return
		}

		items, err := parseDeliveries(w, r, fanout)
		if err != nil {
			var tooLarge *http.MaxBytesError
			if errors.As(err, &tooLarge) {
				writeError(w, http.StatusRequestEntityTooLarge, "request body is too large")
			} else {
				writeError(w, http.StatusBadRequest, err.Error())
			}
			return
		}
		digest, err := fingerprint(items)
		if err != nil {
			writeError(w, http.StatusBadRequest, "invalid event data")
			return
		}
		scope := "fanout"
		if !fanout {
			scope = items[0].Endpoint
		}

		accepted, duplicate, err := a.writes.accept(r.Context(), key, acceptance{
			Scope: scope, Key: idempotency, Fingerprint: digest, Deliveries: items,
		})
		if err != nil {
			writeStoreError(w, err)
			return
		}
		status := http.StatusCreated
		if duplicate {
			status = http.StatusOK
		}
		if fanout {
			writeJSON(w, status, map[string]any{
				"duplicate": duplicate, "routed": len(accepted), "events": accepted,
			})
		} else {
			writeJSON(w, status, accepted[0])
		}
	}
}

func parseDeliveries(w http.ResponseWriter, r *http.Request, fanout bool) ([]delivery, error) {
	limit := int64(maxPayload + 1024)
	if fanout {
		limit *= maxFanout
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, limit))
	decoder.DisallowUnknownFields()

	var items []delivery
	if fanout {
		var batch fanoutRequest
		if err := decodeOne(decoder, &batch); err != nil {
			return nil, err
		}
		if batch.Deliveries != nil {
			if batch.Endpoints != nil || batch.Type != "" || batch.Payload != nil {
				return nil, errors.New("provide deliveries or shared data")
			}
			items = batch.Deliveries
		} else {
			items = make([]delivery, 0, len(batch.Endpoints))
			for _, endpoint := range batch.Endpoints {
				items = append(items, delivery{Endpoint: endpoint, Type: batch.Type, Payload: batch.Payload})
			}
		}
		if len(items) < 2 || len(items) > maxFanout {
			return nil, fmt.Errorf("provide between 2 and %d destinations", maxFanout)
		}
	} else {
		var item delivery
		if err := decodeOne(decoder, &item); err != nil {
			return nil, err
		}
		items = []delivery{item}
	}

	seen := make(map[string]struct{}, len(items))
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
			return nil, err
		}
		item.Payload = payload
	}
	sort.Slice(items, func(i, j int) bool { return items[i].Endpoint < items[j].Endpoint })
	return items, nil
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
	return data, nil
}

func (a api) lookup(w http.ResponseWriter, r *http.Request) {
	digest, authorized := keyDigest(r)
	if !authorized {
		w.Header().Set("WWW-Authenticate", "Bearer")
		writeError(w, http.StatusUnauthorized, "invalid API key")
		return
	}
	id := r.PathValue("id")
	if !uuidPattern.MatchString(id) {
		writeError(w, http.StatusNotFound, "event not found")
		return
	}
	record, err := a.reads.lookup(r.Context(), digest, id)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, record)
}

func writeStoreError(w http.ResponseWriter, err error) {
	var pgErr *pgconn.PgError
	switch {
	case errors.Is(err, errAuthorization):
		w.Header().Set("WWW-Authenticate", "Bearer")
		writeError(w, http.StatusUnauthorized, "invalid API key")
	case errors.Is(err, errDestination):
		writeError(w, http.StatusBadRequest, "destination is unavailable")
	case errors.Is(err, errConflict):
		writeJSON(w, http.StatusConflict, map[string]string{
			"detail": errConflict.Error(), "code": "IDEMPOTENCY_KEY_CONFLICT",
		})
	case errors.Is(err, errQuota):
		writeJSON(w, http.StatusTooManyRequests, map[string]string{
			"detail": errQuota.Error(), "code": "EVENT_QUOTA_EXCEEDED",
		})
	case errors.Is(err, errNotFound):
		writeError(w, http.StatusNotFound, "event not found")
	case errors.As(err, &pgErr) && strings.HasPrefix(pgErr.Code, "22"):
		writeError(w, http.StatusBadRequest, "payload cannot be stored as JSON")
	default:
		w.Header().Set("Retry-After", "1")
		writeError(w, http.StatusServiceUnavailable, "request could not be confirmed")
	}
}

func writeError(w http.ResponseWriter, status int, message string) {
	writeJSON(w, status, map[string]string{"detail": message})
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}
