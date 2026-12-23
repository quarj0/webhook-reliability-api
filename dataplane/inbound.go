package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/xml"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/url"
	"sort"
	"strings"
	"time"
	"unicode/utf8"
)

type inboundMessage struct {
	Key, Type    string
	Reference    string
	Fingerprint  [32]byte
	Body         []byte
	Destinations []string
	Transformed  map[string][]byte
}
type inboundResult struct {
	ID                  string     `json:"id"`
	Type                string     `json:"event_type"`
	Routed              int        `json:"routed"`
	Duplicate           bool       `json:"duplicate"`
	Status              string     `json:"status,omitempty"`
	CreditHoldExpiresAt *time.Time `json:"credit_hold_expires_at,omitempty"`
}
type inboundAcceptor interface {
	acceptInbound(context.Context, inboundSource, inboundMessage) (inboundResult, error)
}

type inboundBatchAcceptor interface {
	acceptInboundBatch(context.Context, inboundSource, []inboundMessage) ([]inboundResult, error)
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
	media, mediaParams, mediaErr := mime.ParseMediaType(r.Header.Get("Content-Type"))
	provider := strings.ToLower(src.Provider)
	formProvider := provider == "twilio" || provider == "braintree"
	dropboxForm := provider == "dropbox_sign" && media == "multipart/form-data"
	if mediaErr != nil ||
		(formProvider && media != "application/x-www-form-urlencoded") ||
		(!formProvider && !dropboxForm && media != "application/json") {
		writeError(w, http.StatusUnsupportedMediaType, "unsupported content type")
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
	if dropboxForm {
		body, err = dropboxCallbackJSON(body, mediaParams["boundary"])
		if err != nil {
			writeError(w, 400, "invalid Dropbox Sign callback")
			return
		}
		media = "application/json"
	}
	if src.Provider == "sumsub" && src.activation != "" {
		switch strings.ToUpper(strings.TrimSpace(r.Header.Get("X-Payload-Digest-Alg"))) {
		case "HMAC_SHA256_HEX", "HMAC_SHA512_HEX":
		default:
			writeError(w, 401, "webhook signature rejected")
			return
		}
	}
	if !inboundSignature(src.Provider, src.Secret, enrichSourceHeaders(r), body, time.Now()) {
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
	if isInboundBatchProvider(src.Provider) {
		messages, err := parseInboundBatch(src, body)
		var results []inboundResult
		if errors.Is(err, errStoredPayloadBudget) {
			reader, ok := a.inbound.(historicalInboundReceiptReader)
			if !ok {
				writeError(w, 400, errStoredPayloadBudget.Error())
				return
			}
			results, err = reader.readHistoricalInboundReceipts(r.Context(), src, messages)
			if errors.Is(err, errHistoricalReceiptMissing) {
				writeError(w, 400, errStoredPayloadBudget.Error())
				return
			}
		} else if err != nil {
			writeError(w, 400, err.Error())
			return
		} else {
			store, ok := a.inbound.(inboundBatchAcceptor)
			if !ok {
				writeError(w, 503, "batched inbound intake is unavailable")
				return
			}
			results, err = store.acceptInboundBatch(r.Context(), src, messages)
		}
		if err != nil {
			writeStoreError(w, err)
			return
		}
		status := http.StatusOK
		for _, result := range results {
			if result.Status == heldCreditStatus && !result.Duplicate {
				status = http.StatusAccepted
				break
			}
		}
		writeJSON(w, status, map[string]any{"events": results})
		return
	}
	msg, err := parseInboundContent(src, body, media)
	if err != nil && !errors.Is(err, errStoredPayloadBudget) {
		writeError(w, 400, err.Error())
		return
	}
	if src.Provider == "standard_webhooks" {
		// The verifier authenticated the exact, unique Webhook-Id value.
		msg.Key = r.Header.Get("Webhook-Id")
	}
	var result inboundResult
	if errors.Is(err, errStoredPayloadBudget) {
		reader, ok := a.inbound.(historicalInboundReceiptReader)
		if !ok {
			writeError(w, 400, errStoredPayloadBudget.Error())
			return
		}
		var results []inboundResult
		results, err = reader.readHistoricalInboundReceipts(r.Context(), src, []inboundMessage{msg})
		if errors.Is(err, errHistoricalReceiptMissing) {
			writeError(w, 400, errStoredPayloadBudget.Error())
			return
		}
		if err == nil {
			result = results[0]
		}
	} else {
		result, err = a.inbound.acceptInbound(r.Context(), src, msg)
	}
	if err != nil {
		writeStoreError(w, err)
		return
	}
	if dropboxForm {
		if result.Status != "" {
			w.Header().Set("X-Hookstride-Status", result.Status)
			w.Header().Set("X-Hookstride-Receipt", result.ID)
			if result.CreditHoldExpiresAt != nil {
				w.Header().Set("X-Hookstride-Hold-Expires-At", result.CreditHoldExpiresAt.UTC().Format(time.RFC3339))
			}
		}
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusOK)
		_, _ = io.WriteString(w, "Hello API Event Received")
		return
	}
	status := http.StatusOK
	if result.Status == heldCreditStatus && !result.Duplicate {
		status = http.StatusAccepted
	}
	writeJSON(w, status, result)
}

func dropboxCallbackJSON(body []byte, boundary string) ([]byte, error) {
	invalid := errors.New("invalid Dropbox Sign callback")
	if boundary == "" || len(boundary) > 70 {
		return nil, invalid
	}
	reader := multipart.NewReader(bytes.NewReader(body), boundary)
	part, err := reader.NextPart()
	if err != nil {
		return nil, invalid
	}
	defer part.Close()
	if part.FormName() != "json" || part.FileName() != "" {
		return nil, invalid
	}
	payload, err := io.ReadAll(part)
	if err != nil || !json.Valid(payload) {
		return nil, invalid
	}
	// Support exactly the vendor's single JSON form field.
	if _, err := reader.NextPart(); !errors.Is(err, io.EOF) {
		return nil, invalid
	}
	return payload, nil
}

func parseInbound(src inboundSource, body []byte) (inboundMessage, error) {
	return parseInboundContent(src, body, "application/json")
}

func parseInboundContent(src inboundSource, body []byte, media string) (inboundMessage, error) {
	msg := inboundMessage{Fingerprint: sha256.Sum256(body), Body: body}
	var data map[string]json.RawMessage
	switch media {
	case "application/json":
		if !utf8.Valid(body) || json.Unmarshal(body, &data) != nil || data == nil {
			return msg, errors.New("expected a JSON object")
		}
	case "application/x-www-form-urlencoded":
		var err error
		data, err = parseFormData(body)
		if err != nil {
			return msg, errors.New("invalid form-encoded payload")
		}
		switch strings.ToLower(src.Provider) {
		case "twilio":
			msg.Type = "twilio.event"
			msg.Body, err = json.Marshal(data)
			if err != nil || len(msg.Body) > maxPayload {
				return msg, errors.New("invalid form-encoded payload")
			}
		case "braintree":
			msg.Type, data, err = parseBraintreePayload(data)
			if err != nil {
				return msg, errors.New("invalid Braintree payload")
			}
			msg.Body, err = json.Marshal(data)
			if err != nil {
				return msg, errors.New("invalid Braintree payload")
			}
		default:
			return msg, errors.New("form-encoded payload is not supported for this provider")
		}
	default:
		return msg, errors.New("unsupported content type")
	}
	str := func(v json.RawMessage) string { var text string; _ = json.Unmarshal(v, &text); return text }
	msg.Key = hex.EncodeToString(msg.Fingerprint[:])
	switch src.Provider {
	case "github":
		msg.Type = "github.event"
	case "gitbucket":
		// The signature covers the body, not X-Github-Event/Delivery.
		msg.Type = "gitbucket.event"
	case "shopify":
		// The body HMAC does not cover Shopify topic or delivery ID headers.
		msg.Type = "shopify.event"
	case "standard_webhooks":
		msg.Type = str(data["type"])
		if msg.Type == "" {
			msg.Type = "standard_webhooks.event"
		}
	case "paystack":
		msg.Type = str(data["event"])
	case "twilio":
		// Twilio status callbacks can reuse MessageSid across distinct events;
		// retain the raw-body fingerprint as the idempotency key.
	case "braintree":
		// The verified notification kind was extracted from bt_payload above.
	default:
		msg.Type = providerEventType(src.Provider, data)
		if msg.Type == "" {
			msg.Type = str(data["type"])
		}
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
	return routeInboundMessage(src, msg, data)
}

func routeInboundMessage(src inboundSource, msg inboundMessage, data map[string]json.RawMessage) (inboundMessage, error) {
	if len(msg.Type) == 0 || len(msg.Type) > 160 || strings.ContainsFunc(msg.Type, func(r rune) bool { return r < 32 || r > 126 }) {
		return msg, errors.New("invalid event type")
	}
	if _, err := storedRawJSONBytes(msg.Body); err != nil {
		return msg, err
	}
	if src.ReferenceRouting {
		msg.Reference = signedInboundReference(data, src.ReferencePath)
		return msg, nil
	}
	ref := signedStringAt(data, "data", "reference")
	if ref == "" {
		ref = signedStringAt(data, "data", "object", "metadata", "reference")
	}
	if ref == "" {
		ref = signedStringAt(data, "reference")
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

func parseFormData(body []byte) (map[string]json.RawMessage, error) {
	values, err := url.ParseQuery(string(body))
	if err != nil {
		return nil, err
	}
	data := make(map[string]json.RawMessage, len(values))
	for key, items := range values {
		if key == "" || !utf8.ValidString(key) || len(items) == 0 {
			return nil, errors.New("invalid form field")
		}
		for _, item := range items {
			if !utf8.ValidString(item) {
				return nil, errors.New("invalid form value")
			}
		}
		var raw []byte
		if len(items) == 1 {
			raw, err = json.Marshal(items[0])
		} else {
			raw, err = json.Marshal(items)
		}
		if err != nil {
			return nil, err
		}
		data[key] = raw
	}
	return data, nil
}

func parseBraintreePayload(form map[string]json.RawMessage) (string, map[string]json.RawMessage, error) {
	var signature, encodedPayload string
	if json.Unmarshal(form["bt_signature"], &signature) != nil ||
		json.Unmarshal(form["bt_payload"], &encodedPayload) != nil ||
		signature == "" || encodedPayload == "" {
		return "", nil, errors.New("missing Braintree signature or payload")
	}

	payload, err := base64.StdEncoding.Strict().DecodeString(encodedPayload)
	if err != nil {
		return "", nil, err
	}
	var notification struct {
		XMLName xml.Name `xml:"notification"`
		Kinds   []string `xml:"kind"`
	}
	if err := xml.Unmarshal(payload, &notification); err != nil ||
		notification.XMLName.Local != "notification" || len(notification.Kinds) != 1 {
		return "", nil, errors.New("invalid Braintree notification")
	}
	kind := strings.TrimSpace(notification.Kinds[0])
	if kind == "" {
		return "", nil, errors.New("missing Braintree notification kind")
	}
	kindJSON, err := json.Marshal(kind)
	if err != nil {
		return "", nil, err
	}
	payloadJSON, err := json.Marshal(string(payload))
	if err != nil {
		return "", nil, err
	}
	return kind, map[string]json.RawMessage{
		"kind":    kindJSON,
		"payload": payloadJSON,
	}, nil
}

// These provider formats have a single event in the authenticated request
// body. Do not infer batch, challenge, or multipart behavior from metadata.
func providerEventType(provider string, data map[string]json.RawMessage) string {
	switch provider {
	case "razorpay":
		return signedStringAt(data, "event")
	case "monnify":
		return signedStringAt(data, "eventType")
	case "telnyx":
		return signedStringAt(data, "data", "event_type")
	case "grafana":
		return signedStringAt(data, "status")
	case "cloudinary":
		return signedStringAt(data, "notification_type")
	case "mailgun":
		return signedStringAt(data, "event-data", "event")
	case "postmark":
		return signedStringAt(data, "RecordType")
	case "dropbox_sign":
		return signedStringAt(data, "event", "event_type")
	}
	// Only use fields in the verified payload. Catalog header metadata
	// is not a claim that a provider signs the corresponding header.
	if spec, ok := defaultSourceReg.Get(provider); ok && spec.EventTypeJSONPath != "" {
		return signedStringAt(data, strings.Split(spec.EventTypeJSONPath, ".")...)
	}
	return ""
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
