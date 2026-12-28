package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"mime"
	"net/http"
	"strconv"
	"strings"
	"time"
)

type deliveryTarget struct {
	extendedRecovery bool
	mtls             *sealedMTLSMaterial
	scope            destinationScope
	url              string
	secret           []byte
	signingProtocol  string
	payloadContract  *deliveryPayloadContract
	authMode         string
	credential       string
	autoReplayPolicy []byte
}

func signedDeliveryRequest(ctx context.Context, target deliveryTarget, job deliveryJob, now time.Time) (*http.Request, error) {
	envelope := struct {
		ID        string          `json:"id"`
		Type      string          `json:"type"`
		CreatedAt time.Time       `json:"created_at"`
		Data      json.RawMessage `json:"data"`
	}{job.id, job.eventType, job.createdAt.UTC(), job.payload}
	var body []byte
	var err error
	if target.payloadContract == nil {
		body, err = json.Marshal(envelope)
	} else {
		body, err = renderDeliveryPayload(job, *target.payloadContract)
	}
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, target.url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	stamp := strconv.FormatInt(now.Unix(), 10)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", "Hookstride-Go-Prototype")
	req.Header.Set("X-Webhook-Id", job.id)
	req.Header.Set("X-Webhook-Destination", target.scope.destination)
	req.Header.Set("X-Webhook-Event", job.eventType)
	switch target.signingProtocol {
	case "", "hookstride_hmac":
		mac := hmac.New(sha256.New, target.secret)
		mac.Write([]byte(stamp + "."))
		mac.Write(body)
		req.Header.Set("X-Webhook-Timestamp", stamp)
		req.Header.Set("X-Webhook-Signature", "v1="+hex.EncodeToString(mac.Sum(nil)))
	case "standard_webhooks":
		key, err := decodeStandardDeliverySecret(string(target.secret))
		if err != nil || job.id == "" || strings.ContainsAny(job.id, ". ,\r\n\t") {
			return nil, errors.New("invalid Standard Webhooks signing configuration")
		}
		mac := hmac.New(sha256.New, key)
		mac.Write([]byte(job.id + "." + stamp + "."))
		mac.Write(body)
		req.Header.Set("Webhook-Id", job.id)
		req.Header.Set("Webhook-Timestamp", stamp)
		req.Header.Set("Webhook-Signature", "v1,"+base64.StdEncoding.EncodeToString(mac.Sum(nil)))
	default:
		return nil, errors.New("invalid signing protocol")
	}
	switch target.authMode {
	case "bearer":
		req.Header.Set("Authorization", "Bearer "+target.credential)
	case "api_key":
		req.Header.Set("X-Api-Key", target.credential)
	}
	return req, nil
}

func decodeStandardDeliverySecret(secret string) ([]byte, error) {
	encoded, present := strings.CutPrefix(secret, "whsec_")
	key, err := base64.StdEncoding.Strict().DecodeString(encoded)
	if !present || err != nil || len(key) < 24 || len(key) > 64 || base64.StdEncoding.EncodeToString(key) != encoded {
		return nil, errors.New("invalid Standard Webhooks signing secret")
	}
	return key, nil
}

// Only server-generated metadata and presence markers are persisted. Never
// retain signature bytes, authentication values, arbitrary headers, or URLs.
func deliveryHeaderEvidence(req *http.Request) (string, map[string]string) {
	evidence := map[string]string{}
	for _, name := range []string{"Content-Type", "User-Agent", "X-Webhook-Id", "X-Webhook-Destination", "X-Webhook-Timestamp", "Webhook-Id", "Webhook-Timestamp"} {
		if value := req.Header.Get(name); value != "" && len(value) <= 160 {
			evidence[name] = value
		}
	}
	protocol := ""
	if req.Header.Get("X-Webhook-Signature") != "" {
		protocol = "hookstride_hmac"
		evidence["X-Webhook-Signature"] = "[REDACTED]"
	}
	if req.Header.Get("Webhook-Signature") != "" {
		protocol = "standard_webhooks"
		evidence["Webhook-Signature"] = "[REDACTED]"
	}
	for _, name := range []string{"Authorization", "X-Api-Key"} {
		if req.Header.Get(name) != "" {
			evidence[name] = "[REDACTED]"
		}
	}
	return protocol, evidence
}

// A receiver controls its headers. Persist only bounded protocol metadata with
// recognized values, never arbitrary receiver text or credential headers.
func deliveryResponseEvidence(response *http.Response) map[string]string {
	result := map[string]string{}
	if response.ContentLength >= 0 && response.Header.Get("Content-Length") != "" {
		result["Content-Length"] = strconv.FormatInt(response.ContentLength, 10)
	}
	media, _, err := mime.ParseMediaType(response.Header.Get("Content-Type"))
	if err == nil {
		switch media {
		case "application/json", "application/problem+json", "text/plain", "text/html", "application/octet-stream":
			result["Content-Type"] = media
		}
	}
	if n, err := strconv.ParseUint(response.Header.Get("Retry-After"), 10, 31); err == nil {
		result["Retry-After"] = strconv.FormatUint(n, 10)
	}
	return result
}
