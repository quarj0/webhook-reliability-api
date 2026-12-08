package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"sort"
	"strings"
	"time"
	"unicode/utf8"
)

type inboundMessage struct {
	Key, Type    string
	Fingerprint  [32]byte
	Body         []byte
	Destinations []string
	Transformed map[string][]byte
}
type inboundResult struct {
	ID        string `json:"id"`
	Type      string `json:"event_type"`
	Routed    int    `json:"routed"`
	Duplicate bool   `json:"duplicate"`
}
type inboundAcceptor interface {
	acceptInbound(context.Context, inboundSource, inboundMessage) (inboundResult, error)
}

func (a api) receiveInbound(w http.ResponseWriter, r *http.Request) {
	id := strings.ToLower(r.PathValue("source"))
	src, ok := a.sources[id]
	if a.managedSources != nil && uuidPattern.MatchString(id) {
		var err error
		src, ok, err = a.managedSources.get(r.Context(), id)
		if err != nil {
			writeStoreError(w, err)
			return
		}
	}
	if !ok {
		http.NotFound(w, r)
		return
	}
	media, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if media != "application/json" {
		writeError(w, 415, "JSON content type required")
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxPayload))
	if err != nil {
		var size *http.MaxBytesError
		if errors.As(err, &size) {
			writeError(w, 413, "payload too large")
		} else {
			writeError(w, 400, "invalid request body")
		}
		return
	}
	now := time.Now()
	var signedID string
	var verified bool
	if src.Provider == "resend" {
		signedID, verified = verifySignedWebhook(src.Secret, svixHeaders, r.Header, body, now)
	} else {
		verified = inboundSignature(src.Provider, src.Secret, r.Header, body, now)
	}
	if !verified {
		writeError(w, 401, "webhook signature rejected")
		return
	}
	if a.admission != nil {
		release := a.admission.enter(w, r, src.Project)
		if release == nil {
			return
		}
		defer release()
	}
	msg, err := parseInbound(src, body)
	if err != nil {
		writeError(w, 400, err.Error())
		return
	}
	if signedID != "" {
		msg.Key = signedID
	}
	result, err := a.inbound.acceptInbound(r.Context(), src, msg)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, 200, result)
}
func parseInbound(src inboundSource, body []byte) (inboundMessage, error) {
	msg := inboundMessage{Fingerprint: sha256.Sum256(body), Body: body}
	var data map[string]json.RawMessage
	if !utf8.Valid(body) || json.Unmarshal(body, &data) != nil || data == nil {
		return msg, errors.New("expected a JSON object")
	}
	str := func(v json.RawMessage) string { var text string; _ = json.Unmarshal(v, &text); return text }
	msg.Key = hex.EncodeToString(msg.Fingerprint[:])
	switch src.Provider {
	case "github":
		msg.Type = "github.event"
	case "shopify":
		// The body HMAC does not cover Shopify topic or delivery ID headers.
		msg.Type = "shopify.event"
	case "paystack":
		msg.Type = str(data["event"])
	case "resend":
		msg.Type = str(data["type"])
	default:
		msg.Type = str(data["type"])
		if msg.Type == "" {
			msg.Type = str(data["event_type"])
		}
		if id, ok := data["id"]; ok && string(id) != "null" {
			v := str(id)
			if v == "" || len(v) > 255 || strings.ContainsRune(v, 0) {
				return msg, errors.New("invalid signed event ID")
			}
			msg.Key = v
		}
	}
	if len(msg.Type) == 0 || len(msg.Type) > 160 || strings.ContainsFunc(msg.Type, func(r rune) bool { return r < 32 || r > 126 }) {
		return msg, errors.New("invalid event type")
	}
	ref := signedStringAt(data, "data", "reference")
	if ref == "" {
		ref = signedStringAt(data, "data", "object", "metadata", "reference")
	}
	if ref == "" {
		ref = str(data["reference"])
	}
	destinations := map[string]bool{}
	for _, route := range src.Routes {
		prefix, wild := strings.CutSuffix(route.Pattern, "*")
		if (route.Reference == "" || route.Reference == ref) && (route.Pattern == msg.Type || wild && strings.HasPrefix(msg.Type, prefix)) && route.matchesConditions(data) {
			destinations[strings.ToLower(route.Destination)] = true
		}
	}
	if len(destinations) > maxFanout {
		return msg, errors.New("too many matching destinations")
	}
	for id := range destinations {
		msg.Destinations = append(msg.Destinations, id)
	}
	sort.Strings(msg.Destinations)
	if len(src.Transforms) != 0 {
		if !validInboundTransforms(src) {
			return msg, errors.New("invalid payload transformation configuration")
		}
		msg.Transformed = make(map[string][]byte)
		for _, id := range msg.Destinations {
			if fields, ok := src.Transforms[id]; ok {
				projected, err := projectInboundPayload(data, fields)
				if err != nil {
					return msg, err
				}
				msg.Transformed[id] = projected
			}
		}
	}
	return msg, nil
}

func signedStringAt(data map[string]json.RawMessage, path ...string) string {
	for _, key := range path[:len(path)-1] {
		var nested map[string]json.RawMessage
		if err := json.Unmarshal(data[key], &nested); err != nil {
			return ""
		}
		data = nested
	}
	var value string
	_ = json.Unmarshal(data[path[len(path)-1]], &value)
	return value
}
