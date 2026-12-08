package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
)

type signedWebhookHeaders struct{ id, timestamp, signature string }

var svixHeaders = signedWebhookHeaders{"Svix-Id", "Svix-Timestamp", "Svix-Signature"}
var standardWebhookHeaders = signedWebhookHeaders{"Webhook-Id", "Webhook-Timestamp", "Webhook-Signature"}
var signedWebhookID = regexp.MustCompile(`^[A-Za-z0-9_-]{1,255}$`)

// verifySignedWebhook authenticates the exact request bytes and the message ID.
// A connection selects one header family; fields are never mixed across families.
func verifySignedWebhook(secret string, fields signedWebhookHeaders, headers http.Header, body []byte, now time.Time) (string, bool) {
	one := func(name string) string {
		vs := headers.Values(name)
		if len(vs) != 1 {
			return ""
		}
		return vs[0]
	}
	id, stamp, signatures := one(fields.id), one(fields.timestamp), one(fields.signature)
	if !signedWebhookID.MatchString(id) || !stampPattern.MatchString(stamp) || len(signatures) == 0 || len(signatures) > 2048 {
		return "", false
	}
	ts, err := strconv.ParseInt(stamp, 10, 64)
	epoch := now.Unix()
	if err != nil || epoch < 0 || ts < epoch-300 || ts > epoch+300 {
		return "", false
	}
	key := decodeSignedWebhookKey(secret)
	if key == nil {
		return "", false
	}
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(id + "." + stamp + "."))
	mac.Write(body)
	expected := mac.Sum(nil)
	values := strings.Fields(signatures)
	if len(values) == 0 || len(values) > 16 {
		return "", false
	}
	for _, value := range values {
		encoded, ok := strings.CutPrefix(value, "v1,")
		if !ok {
			continue
		}
		supplied, err := base64.StdEncoding.Strict().DecodeString(encoded)
		if err == nil && len(supplied) == sha256.Size && hmac.Equal(expected, supplied) {
			return id, true
		}
	}
	return "", false
}

func decodeSignedWebhookKey(secret string) []byte {
	encoded, ok := strings.CutPrefix(secret, "whsec_")
	if !ok || len(encoded) == 0 || len(encoded) > 256 || strings.ContainsAny(encoded, "\r\n") {
		return nil
	}
	key, err := base64.StdEncoding.Strict().DecodeString(encoded)
	if err != nil || len(key) < 16 || len(key) > 64 {
		return nil
	}
	return key
}
