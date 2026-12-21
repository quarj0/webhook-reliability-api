package sources

import (
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/sha512"
	"crypto/subtle"
	"encoding/base64"
	"encoding/hex"
	"hash"
	"net/http"
	"strconv"
	"strings"
	"time"
)

const defaultTimestampToleranceSec int64 = 300

func newHMAC(alg HashAlg, key []byte) (hash.Hash, error) {
	switch alg {
	case HashSHA256, "":
		return hmac.New(sha256.New, key), nil
	case HashSHA512:
		return hmac.New(sha512.New, key), nil
	case HashSHA1:
		return hmac.New(sha1.New, key), nil
	default:
		return nil, ErrUnsupportedScheme
	}
}

func isCaseSensitiveEncoding(enc Encoding) bool {
	return enc == EncodingBase64 || enc == EncodingBase64URL
}

func encodeMAC(sum []byte, enc Encoding) string {
	switch enc {
	case EncodingBase64:
		return base64.StdEncoding.EncodeToString(sum)
	case EncodingBase64URL:
		return base64.RawURLEncoding.EncodeToString(sum)
	default:
		return hex.EncodeToString(sum)
	}
}

func constantTimeEqualString(a, b string) bool {
	if len(a) == 0 || len(b) == 0 {
		return false
	}
	return subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1
}

func decodeSecretBytes(secret string, stripPrefix string, b64 bool) ([]byte, error) {
	if stripPrefix != "" {
		secret = strings.TrimPrefix(secret, stripPrefix)
	}
	if b64 {
		decoded, err := base64.StdEncoding.DecodeString(secret)
		if err != nil {
			return nil, ErrMissingSecret
		}
		return decoded, nil
	}
	return []byte(secret), nil
}

func parseUnixTimestamp(raw string) (int64, error) {
	raw = strings.TrimSpace(raw)
	if len(raw) == 0 || len(raw) > 15 {
		return 0, ErrInvalidTimestamp
	}
	for i := 0; i < len(raw); i++ {
		if raw[i] < '0' || raw[i] > '9' {
			return 0, ErrInvalidTimestamp
		}
	}
	ts, err := strconv.ParseInt(raw, 10, 64)
	if err != nil || ts <= 0 {
		return 0, ErrInvalidTimestamp
	}
	return ts, nil
}

func checkSkew(ts int64, tolerance int64, now time.Time) error {
	return checkSkewUnit(ts, tolerance, now, false)
}

func checkSkewUnit(ts int64, tolerance int64, now time.Time, inMillis bool) error {
	if tolerance <= 0 {
		tolerance = defaultTimestampToleranceSec
	}
	var diff int64
	if inMillis {
		diff = now.UnixMilli() - ts
		tolerance *= 1000
	} else {
		diff = now.Unix() - ts
	}
	if diff < 0 {
		diff = -diff
	}
	if diff > tolerance {
		return ErrTimestampOutOfSkew
	}
	return nil
}

func verifyHMACBody(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	if spec.SignaturePrefix != "" {
		if !strings.HasPrefix(supplied, spec.SignaturePrefix) {
			return ErrInvalidSignature
		}
		supplied = strings.TrimPrefix(supplied, spec.SignaturePrefix)
	}

	var payload []byte
	if spec.RequireTimestamp {
		rawTS := strings.TrimSpace(headers.Get(spec.TimestampHeader))
		ts, err := parseUnixTimestamp(rawTS)
		if err != nil {
			return err
		}
		if err := checkSkewUnit(ts, spec.TimestampTolerance, now, spec.TimestampInMillis); err != nil {
			return err
		}
		sep := spec.TimestampSeparator
		if sep == "" {
			sep = "."
		}
		payload = make([]byte, 0, len(rawTS)+len(sep)+len(body))
		payload = append(payload, rawTS...)
		payload = append(payload, sep...)
		payload = append(payload, body...)
	} else {
		payload = body
	}

	keyBytes, err := decodeSecretBytes(secret, spec.SecretPrefixToStrip, spec.Base64DecodeSecret)
	if err != nil {
		return err
	}
	mac, err := newHMAC(spec.Hash, keyBytes)
	if err != nil {
		return err
	}
	_, _ = mac.Write(payload)
	expected := encodeMAC(mac.Sum(nil), spec.Encoding)
	if !isCaseSensitiveEncoding(spec.Encoding) {
		supplied = strings.ToLower(supplied)
		expected = strings.ToLower(expected)
	}
	if !constantTimeEqualString(expected, supplied) {
		return ErrInvalidSignature
	}
	return nil
}

func verifyHMACPrefixedTS(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	rawTS := strings.TrimSpace(headers.Get(spec.TimestampHeader))
	ts, err := parseUnixTimestamp(rawTS)
	if err != nil {
		return err
	}
	if err := checkSkewUnit(ts, spec.TimestampTolerance, now, spec.TimestampInMillis); err != nil {
		return err
	}
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	if spec.SignaturePrefix != "" {
		if !strings.HasPrefix(supplied, spec.SignaturePrefix) {
			return ErrInvalidSignature
		}
		supplied = strings.TrimPrefix(supplied, spec.SignaturePrefix)
	}
	sep := spec.TimestampSeparator
	if sep == "" {
		sep = ":"
	}
	prefix := spec.TimestampPrefix + sep + rawTS + sep
	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(prefix))
	_, _ = mac.Write(body)
	expected := encodeMAC(mac.Sum(nil), spec.Encoding)
	if !isCaseSensitiveEncoding(spec.Encoding) {
		expected = strings.ToLower(expected)
		supplied = strings.ToLower(supplied)
	}
	if !constantTimeEqualString(expected, supplied) {
		return ErrInvalidSignature
	}
	return nil
}

func verifyKVTimestampHMAC(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	headerVal := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if headerVal == "" {
		return ErrMissingSignature
	}
	kvSep := spec.KVSeparator
	if kvSep == "" {
		kvSep = ","
	}
	tsKey := spec.KVTimestampKey
	if tsKey == "" {
		tsKey = "t"
	}
	sigKey := spec.KVSignatureKey
	if sigKey == "" {
		sigKey = "v1"
	}
	caseSensitive := isCaseSensitiveEncoding(spec.Encoding)

	var rawTS string
	var candidates []string
	for _, part := range strings.Split(headerVal, kvSep) {
		k, v, ok := strings.Cut(strings.TrimSpace(part), "=")
		if !ok {
			continue
		}
		k = strings.TrimSpace(k)
		v = strings.TrimSpace(v)
		if k == tsKey && rawTS == "" {
			rawTS = v
		} else if k == sigKey && v != "" {
			if !caseSensitive {
				v = strings.ToLower(v)
			}
			candidates = append(candidates, v)
		}
	}

	ts, err := parseUnixTimestamp(rawTS)
	if err != nil {
		return err
	}
	if err := checkSkewUnit(ts, spec.TimestampTolerance, now, spec.TimestampInMillis); err != nil {
		return err
	}
	if len(candidates) == 0 {
		return ErrMissingSignature
	}

	sep := spec.TimestampSeparator
	if sep == "" {
		sep = "."
	}
	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(rawTS))
	_, _ = mac.Write([]byte(sep))
	_, _ = mac.Write(body)
	expected := encodeMAC(mac.Sum(nil), spec.Encoding)
	if !caseSensitive {
		expected = strings.ToLower(expected)
	}

	limit := len(candidates)
	if !spec.AcceptMultipleKVKeys && limit > 1 {
		limit = 1
	}
	for i := 0; i < limit; i++ {
		if constantTimeEqualString(expected, candidates[i]) {
			return nil
		}
	}
	return ErrInvalidSignature
}

func verifyStandardWebhooks(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	id := strings.TrimSpace(headers.Get(spec.IDHeader))
	rawTS := strings.TrimSpace(headers.Get(spec.TimestampHeader))
	sigHeader := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if spec.Slug == "standard_webhooks" {
		// Do not allow duplicate fields, ambiguous signed delimiters, or
		// noncanonical values which could be interpreted differently downstream.
		for _, field := range []string{spec.IDHeader, spec.TimestampHeader, spec.SignatureHeader} {
			values := headers.Values(field)
			if len(values) != 1 || values[0] != strings.TrimSpace(values[0]) {
				return ErrInvalidSignature
			}
		}
		if len(id) > 255 || strings.ContainsFunc(id, func(r rune) bool { return r <= 32 || r >= 127 || r == '.' || r == ',' }) ||
			len(rawTS) > 12 || strings.ContainsFunc(rawTS, func(r rune) bool { return r < '0' || r > '9' }) ||
			len(sigHeader) > 4096 || len(strings.Fields(sigHeader)) > 32 || !strings.HasPrefix(secret, "whsec_") {
			return ErrInvalidSignature
		}
		encoded := strings.TrimPrefix(secret, "whsec_")
		key, err := base64.StdEncoding.Strict().DecodeString(encoded)
		if err != nil || len(key) < 24 || len(key) > 64 || base64.StdEncoding.EncodeToString(key) != encoded {
			return ErrInvalidSignature
		}
	}
	if id == "" || sigHeader == "" {
		return ErrMissingSignature
	}
	ts, err := parseUnixTimestamp(rawTS)
	if err != nil {
		return err
	}
	if err := checkSkew(ts, spec.TimestampTolerance, now); err != nil {
		return err
	}

	keyBytes, err := decodeSecretBytes(secret, spec.SecretPrefixToStrip, spec.Base64DecodeSecret)
	if err != nil {
		return err
	}

	mac, err := newHMAC(HashSHA256, keyBytes)
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(id + "." + rawTS + "."))
	_, _ = mac.Write(body)
	expected := base64.StdEncoding.EncodeToString(mac.Sum(nil))

	// Signatures are space-delimited entries formatted as "v1,<base64>".
	for _, token := range strings.Fields(sigHeader) {
		version, value, ok := strings.Cut(token, ",")
		if !ok || version != "v1" {
			continue
		}
		if constantTimeEqualString(expected, value) {
			return nil
		}
	}
	return ErrInvalidSignature
}

func verifySharedSecretHeader(spec ProviderSpec, secret string, headers http.Header) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	if !constantTimeEqualString(secret, supplied) {
		return ErrInvalidSignature
	}
	return nil
}

func verifyEd25519Timestamp(spec ProviderSpec, pubKeyHex string, headers http.Header, body []byte, now time.Time) error {
	sigHex := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	rawTS := strings.TrimSpace(headers.Get(spec.TimestampHeader))
	if sigHex == "" || rawTS == "" {
		return ErrMissingSignature
	}
	ts, err := parseUnixTimestamp(rawTS)
	if err != nil {
		return err
	}
	if err := checkSkew(ts, spec.TimestampTolerance, now); err != nil {
		return err
	}
	pub, err := hex.DecodeString(strings.TrimSpace(pubKeyHex))
	if err != nil || len(pub) != ed25519.PublicKeySize {
		return ErrMissingSecret
	}
	sig, err := hex.DecodeString(sigHex)
	if err != nil || len(sig) != ed25519.SignatureSize {
		return ErrInvalidSignature
	}
	msg := make([]byte, 0, len(rawTS)+len(body))
	msg = append(msg, rawTS...)
	msg = append(msg, body...)
	if !ed25519.Verify(ed25519.PublicKey(pub), msg, sig) {
		return ErrInvalidSignature
	}
	return nil
}
