package main

import (
	"crypto/hmac"
	"crypto/sha512"
	"encoding/hex"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/quarj0/webhook-reliability-api/dataplane/sources"
)

var (
	stampPattern     = regexp.MustCompile("^[0-9]{1,12}$")
	paystackID       = regexp.MustCompile("^whk_[A-Za-z0-9_-]+$")
	defaultSourceReg = sources.DefaultRegistry()
)

// Evidence is derived from the verifier that actually accepted this request,
// not from untrusted headers or the source's later configuration.
func inboundVerification(provider, secret string, headers http.Header, body []byte, now time.Time) (string, string, bool) {
	provider = strings.ToLower(strings.TrimSpace(provider))
	if provider == "paystack" && strings.HasPrefix(secret, "whsec_") {
		if verifyPaystackV2(secret, headers, body, now) {
			return provider, "paystack_v2", true
		}
		return "", "", false
	}
	spec, ok := defaultSourceReg.Get(provider)
	if !ok {
		return "", "", false
	}
	// Reject duplicate auth headers so callers cannot smuggle conflicting signatures.
	for _, key := range []string{spec.SignatureHeader, spec.TimestampHeader, spec.IDHeader} {
		if key != "" && !strings.HasPrefix(key, "body.") && len(headers.Values(key)) > 1 {
			return "", "", false
		}
	}
	if defaultSourceReg.Verify(provider, secret, headers, body, now) != nil {
		return "", "", false
	}
	scheme := string(spec.Scheme)
	// The body-HMAC verifier can authenticate timestamp-prefixed bytes and
	// several hashes; retain the exact variant, not merely the broad family.
	if spec.Scheme == sources.SchemeHMACBody {
		switch spec.Hash {
		case sources.HashSHA1, sources.HashSHA256, sources.HashSHA512:
			scheme = "hmac_" + string(spec.Hash)
			if spec.RequireTimestamp {
				scheme = "timestamp_" + scheme
			}
		}
	}
	if spec.Scheme == sources.SchemeSumsubDigest {
		switch strings.ToUpper(strings.TrimSpace(headers.Get("X-Payload-Digest-Alg"))) {
		case "", "HMAC_SHA256_HEX":
			scheme = "sumsub_digest_sha256"
		case "HMAC_SHA512_HEX":
			scheme = "sumsub_digest_sha512"
		case "HMAC_SHA1_HEX":
			scheme = "sumsub_digest_sha1"
		}
	}
	return spec.Slug, scheme, true
}

func inboundSignature(provider, secret string, headers http.Header, body []byte, now time.Time) bool {
	_, _, verified := inboundVerification(provider, secret, headers, body, now)
	return verified
}

func verifyPaystackV2(secret string, headers http.Header, body []byte, now time.Time) bool {
	values := headers.Values("Paystack-Signature")
	if len(values) != 1 {
		return false
	}
	var stamps, signatures []string
	for _, part := range strings.Split(values[0], ",") {
		k, v, _ := strings.Cut(strings.TrimSpace(part), "=")
		switch k {
		case "t":
			stamps = append(stamps, v)
		case "v1":
			signatures = append(signatures, v)
		}
	}
	if len(stamps) != 1 || !stampPattern.MatchString(stamps[0]) {
		return false
	}
	ts, err := strconv.ParseInt(stamps[0], 10, 64)
	if err != nil || ts < now.Unix()-300 || ts > now.Unix()+300 {
		return false
	}
	mac := hmac.New(sha512.New, []byte(secret))
	mac.Write([]byte(stamps[0] + "."))
	mac.Write(body)
	expected := mac.Sum(nil)
	for _, s := range signatures {
		id, v, ok := strings.Cut(s, ":")
		if !ok || !paystackID.MatchString(id) {
			continue
		}
		supplied, err := hex.DecodeString(v)
		if err != nil || len(supplied) != sha512.Size {
			continue
		}
		if hmac.Equal(supplied, expected) {
			return true
		}
	}
	return false
}
