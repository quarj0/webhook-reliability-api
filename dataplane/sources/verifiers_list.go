package sources

import (
	"net/http"
	"strings"
)

// SchemeVersionedListHMAC verifies comma- or space-delimited versioned HMAC
// digests over the raw body with no timestamp (e.g. PagerDuty v3:
// "X-PagerDuty-Signature: v1=<hex>, v1=<hex>").
func verifyVersionedListHMAC(spec ProviderSpec, secret string, headers http.Header, body []byte) error {
	headerVal := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if headerVal == "" {
		return ErrMissingSignature
	}

	listSep := spec.KVSeparator
	if listSep == "" {
		listSep = ","
	}
	var entries []string
	switch listSep {
	case ",":
		for part := range strings.SplitSeq(headerVal, ",") {
			entries = append(entries, strings.Fields(part)...)
		}
	case " ":
		entries = strings.Fields(headerVal)
	default:
		entries = strings.Split(headerVal, listSep)
	}
	sigKey := spec.KVSignatureKey
	if sigKey == "" {
		sigKey = "v1"
	}

	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write(body)
	expected := encodeMAC(mac.Sum(nil), spec.Encoding)
	if spec.Encoding != EncodingBase64 {
		expected = strings.ToLower(expected)
	}

	foundAny := false
	for _, entry := range entries {
		entry = strings.TrimSpace(entry)
		if entry == "" {
			continue
		}
		version, value, ok := strings.Cut(entry, "=")
		if !ok || strings.TrimSpace(version) != sigKey {
			continue
		}
		foundAny = true
		candidate := strings.TrimSpace(value)
		if spec.Encoding != EncodingBase64 {
			candidate = strings.ToLower(candidate)
		}
		if constantTimeEqualString(expected, candidate) {
			return nil
		}
	}
	if !foundAny {
		return ErrMissingSignature
	}
	return ErrInvalidSignature
}
