package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"strconv"
	"time"
)

type deliveryTarget struct {
	dispatchRPS int
	scope           destinationScope
	url             string
	secret          []byte
	payloadContract *deliveryPayloadContract
	authMode        string
	credential      string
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
	mac := hmac.New(sha256.New, target.secret)
	mac.Write([]byte(stamp + "."))
	mac.Write(body)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", "Hookstride-Go-Prototype")
	req.Header.Set("X-Webhook-Id", job.id)
	req.Header.Set("X-Webhook-Destination", target.scope.destination)
	req.Header.Set("X-Webhook-Event", job.eventType)
	req.Header.Set("X-Webhook-Timestamp", stamp)
	req.Header.Set("X-Webhook-Signature", "v1="+hex.EncodeToString(mac.Sum(nil)))
	switch target.authMode {
	case "bearer":
		req.Header.Set("Authorization", "Bearer "+target.credential)
	case "api_key":
		req.Header.Set("X-Api-Key", target.credential)
	}
	return req, nil
}
