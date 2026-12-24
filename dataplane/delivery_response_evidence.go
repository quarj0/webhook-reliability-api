package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"strconv"
	"strings"
)

const responseEvidenceBytes = 4096
const responseRedacted = "[REDACTED]"

// A receiver's response is untrusted diagnostic input, not an authorization
// assertion. Keep only named protocol fields and fixed public status words;
// arbitrary text, property names, URLs, identifiers and credential values
// never enter the persisted excerpt.
var responseEvidenceWords = map[string]bool{
	"ok": true, "success": true, "accepted": true, "error": true,
	"failed": true, "rejected": true, "bad_request": true, "invalid_request": true,
	"unauthorized": true, "forbidden": true, "not_found": true,
	"conflict": true, "duplicate": true, "rate_limited": true,
	"rate_limit_exceeded": true, "too_many_requests": true, "timeout": true,
	"unavailable": true, "service_unavailable": true, "internal_server_error": true,
}

func responseEvidenceScalar(key string, raw json.RawMessage) any {
	var value any
	if err := json.Unmarshal(raw, &value); err != nil {
		return responseRedacted
	}
	if s, ok := value.(string); ok && responseEvidenceWords[s] {
		return s
	}
	switch key {
	case "ok", "success", "retryable":
		if b, ok := value.(bool); ok {
			return b
		}
	case "status", "code", "error_code":
		if n, err := strconv.Atoi(string(bytes.TrimSpace(raw))); err == nil && n >= 100 && n <= 599 {
			return n
		}
	}
	return responseRedacted
}

func responseEvidenceJSON(raw []byte) (map[string]any, string) {
	decoder := json.NewDecoder(bytes.NewReader(raw))
	token, err := decoder.Token()
	if err != nil {
		return nil, "invalid_json"
	}
	if token != json.Delim('{') {
		return nil, "unsupported_content"
	}
	result := map[string]any{}
	seen := map[string]bool{}
	for decoder.More() {
		keyToken, err := decoder.Token()
		key, ok := keyToken.(string)
		if err != nil || !ok || seen[key] {
			return nil, "invalid_json"
		}
		seen[key] = true
		var rawValue json.RawMessage
		if decoder.Decode(&rawValue) != nil {
			return nil, "invalid_json"
		}
		switch key {
		case "ok", "success", "retryable", "status", "code", "error", "error_code", "message":
			result[key] = responseEvidenceScalar(key, rawValue)
		}
	}
	if token, err := decoder.Token(); err != nil || token != json.Delim('}') {
		return nil, "invalid_json"
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return nil, "invalid_json"
	}
	if len(result) == 0 {
		return nil, "redacted"
	}
	return result, "redacted_json"
}

// Consume exactly the prior small-response drain budget, never an extra read
// to distinguish a full body from truncation. The caller still closes the body;
// HTTP status, retry policy and response-to-headers timing remain unchanged.
func readDeliveryResponseEvidence(response *http.Response) (map[string]any, string) {
	if response.StatusCode < 100 || response.StatusCode > 599 {
		// net/http can parse nonstandard status codes. Preserve its existing
		// delivery result, but do not make unsupported evidence fail the write.
		_, _ = io.CopyN(io.Discard, response.Body, responseEvidenceBytes)
		return nil, ""
	}
	mediaType, _, mediaErr := mime.ParseMediaType(response.Header.Get("Content-Type"))
	supportedType := mediaErr == nil && (mediaType == "application/json" ||
		strings.HasPrefix(mediaType, "application/") && strings.HasSuffix(mediaType, "+json") ||
		mediaType == "text/plain")
	encoding := response.Header.Get("Content-Encoding")
	supportedEncoding := encoding == "" || strings.EqualFold(encoding, "identity")
	// Most non-JSON/encoded responses need no new buffer; preserve the old
	// discard path and still distinguish empty, over-budget and unreadable.
	var buffer bytes.Buffer
	var sink io.Writer = io.Discard
	if supportedType && supportedEncoding && response.Body != http.NoBody {
		sink = &buffer
	}
	n, err := io.CopyN(sink, response.Body, responseEvidenceBytes)
	switch {
	case err == nil:
		return nil, "over_budget"
	case !errors.Is(err, io.EOF):
		return nil, "unreadable"
	case n == 0:
		return nil, "empty"
	}
	if !supportedType || !supportedEncoding {
		return nil, "unsupported_content"
	}
	raw := buffer.Bytes()
	switch {
	case mediaType == "application/json" || strings.HasPrefix(mediaType, "application/") && strings.HasSuffix(mediaType, "+json"):
		return responseEvidenceJSON(raw)
	case mediaType == "text/plain":
		plain := strings.ToLower(strings.TrimSpace(string(raw)))
		if responseEvidenceWords[plain] {
			return map[string]any{"message": plain}, "safe_text"
		}
		return nil, "redacted"
	default:
		return nil, "unsupported_content"
	}
}
