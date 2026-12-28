package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Review-only provider-specific bearer contract. The ordinary HTTP listener
// is behind TLS termination, so a caller-supplied forwarded-protocol header
// does not establish transport authority. A separately commissioned edge
// must attest the actual externally authenticated HTTPS request, bound to
// the original body and source. This helper does not enable a source or
// change the accepted billing provider catalog.
const bearerEdgeProofHeader = "X-Hookstride-Bearer-Edge"
const bearerEdgeSignatureHeader = "X-Hookstride-Bearer-Edge-Signature"

var bearerEdgeHostLabel = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Review-only provider-specific bearer contract. The ordinary HTTP listener
// is behind TLS termination, so a caller-supplied forwarded-protocol header
// does not establish transport authority. A separately commissioned edge
// must attest the actual externally authenticated HTTPS request, bound to
// the original body and source. This helper does not enable a source or
// change the accepted billing provider catalog.
const bearerEdgeProofHeader = "X-Hookstride-Bearer-Edge"
const bearerEdgeSignatureHeader = "X-Hookstride-Bearer-Edge-Signature"

)
var telegramTokenPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{16,256}$`)
var chargebeeEventIDPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{1,255}$`)
var canonicalPositiveIDPattern = regexp.MustCompile(`^[1-9][0-9]{0,18}package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Review-only provider-specific bearer contract. The ordinary HTTP listener
// is behind TLS termination, so a caller-supplied forwarded-protocol header
// does not establish transport authority. A separately commissioned edge
// must attest the actual externally authenticated HTTPS request, bound to
// the original body and source. This helper does not enable a source or
// change the accepted billing provider catalog.
const bearerEdgeProofHeader = "X-Hookstride-Bearer-Edge"
const bearerEdgeSignatureHeader = "X-Hookstride-Bearer-Edge-Signature"

var bearerEdgeHostLabel = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Review-only provider-specific bearer contract. The ordinary HTTP listener
// is behind TLS termination, so a caller-supplied forwarded-protocol header
// does not establish transport authority. A separately commissioned edge
// must attest the actual externally authenticated HTTPS request, bound to
// the original body and source. This helper does not enable a source or
// change the accepted billing provider catalog.
const bearerEdgeProofHeader = "X-Hookstride-Bearer-Edge"
const bearerEdgeSignatureHeader = "X-Hookstride-Bearer-Edge-Signature"

)
var telegramTokenPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{16,256}$`)
var chargebeeEventIDPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{1,255}$`)
)
var bearerNoncePattern = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Review-only provider-specific bearer contract. The ordinary HTTP listener
// is behind TLS termination, so a caller-supplied forwarded-protocol header
// does not establish transport authority. A separately commissioned edge
// must attest the actual externally authenticated HTTPS request, bound to
// the original body and source. This helper does not enable a source or
// change the accepted billing provider catalog.
const bearerEdgeProofHeader = "X-Hookstride-Bearer-Edge"
const bearerEdgeSignatureHeader = "X-Hookstride-Bearer-Edge-Signature"

var bearerEdgeHostLabel = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Review-only provider-specific bearer contract. The ordinary HTTP listener
// is behind TLS termination, so a caller-supplied forwarded-protocol header
// does not establish transport authority. A separately commissioned edge
// must attest the actual externally authenticated HTTPS request, bound to
// the original body and source. This helper does not enable a source or
// change the accepted billing provider catalog.
const bearerEdgeProofHeader = "X-Hookstride-Bearer-Edge"
const bearerEdgeSignatureHeader = "X-Hookstride-Bearer-Edge-Signature"

)
var telegramTokenPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{16,256}$`)
var chargebeeEventIDPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{1,255}$`)
)

type bearerEdgeNotification struct {
	key         string
	eventType   string
	fingerprint [32]byte
	rawBytes    int
	edgeNonce string
	edgeProofDigest [32]byte
}

type bearerEdgeObservation struct {
	nonce string
	proofDigest [32]byte
}

func exactBearerEdgeHost(host string) bool {
	if len(host) == 0 || len(host) > 253 || net.ParseIP(host) != nil { return false }
	labels := strings.Split(host, ".")
	if len(labels) < 2 { return false }
	for _, label := range labels {
		if !bearerEdgeHostLabel.MatchString(label) { return false }
	}
	return true
}

func bearerCredentialHeader(provider string) string {
	switch provider {
	case "telegram":
		return "X-Telegram-Bot-Api-Secret-Token"
	case "chargebee":
		return "Authorization"
	default:
		return ""
	}
}

// Header values are bound by a purpose-separated keyed tag, never an exposed
// password hash. The same edge proof cannot be applied with a different
// provider credential even if its body/path were otherwise unchanged.
func bearerCredentialBinding(provider string, headers http.Header, key []byte) (string, bool) {
	name := bearerCredentialHeader(provider)
	if name == "" { return "", false }
	value, ok := singleBearerHeader(headers, name)
	if !ok || len(value) > 1024 { return "", false }
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte("hookstride-bearer-credential-v1\n"+provider+"\n"+name+"\n"+value))
	return hex.EncodeToString(mac.Sum(nil)), true
}

func bearerHeaderValues(headers http.Header, name string) []string {
	var values []string
	for key, items := range headers {
		if strings.EqualFold(key, name) {
			values = append(values, items...)
		}
	}
	return values
}

func singleBearerHeader(headers http.Header, name string) (string, bool) {
	values := bearerHeaderValues(headers, name)
	if len(values) != 1 || values[0] == "" || strings.TrimSpace(values[0]) != values[0] ||
		strings.ContainsFunc(values[0], func(r rune) bool { return r < 32 || r > 126 }) {
		return "", false
	}
	return values[0], true
}

// Canonical signed representation:
// version, external HTTPS host, method, exact raw path, source UUID,
// positive Unix timestamp, edge nonce, lowercase SHA256(raw body), exact
// provider and purpose-separated keyed credential binding.
// All lexical fields are bounded before authentication. The independent edge
// signer must strip inbound proof headers and attest only its own TLS request.
func verifyBearerEdgeProof(
	r *http.Request, sourceID, provider, expectedHost string, key, raw []byte, now time.Time,
) (bearerEdgeObservation, bool) {
	var observation bearerEdgeObservation
	if r == nil || r.URL == nil || len(key) != sha256.Size || len(raw) < 1 || len(raw) > maxPayload ||
		r.Method != http.MethodPost || !exactBearerEdgeHost(expectedHost) ||
		r.Host != expectedHost || !uuidPattern.MatchString(sourceID) ||
		sourceID != strings.ToLower(sourceID) || sourceID == "00000000-0000-0000-0000-000000000000" ||
		r.URL.EscapedPath() != "/ingest/v2/"+sourceID+"/" || r.URL.RawQuery != "" ||
		r.URL.ForceQuery || r.URL.Fragment != "" {
		return observation, false
	}
	contentType, contentOK := singleBearerHeader(r.Header, "Content-Type")
	media, _, mediaErr := mime.ParseMediaType(contentType)
	if !contentOK || mediaErr != nil || media != "application/json" ||
		len(bearerHeaderValues(r.Header, "Content-Encoding")) != 0 {
		return observation, false
	}
	encoded, ok := singleBearerHeader(r.Header, bearerEdgeProofHeader)
	signature, sigOK := singleBearerHeader(r.Header, bearerEdgeSignatureHeader)
	if !ok || !sigOK || len(encoded) > 1360 || len(signature) != 43 {
		return observation, false
	}
	proof, err := base64.RawURLEncoding.Strict().DecodeString(encoded)
	tag, tagErr := base64.RawURLEncoding.Strict().DecodeString(signature)
	if err != nil || tagErr != nil || len(tag) != sha256.Size || len(proof) > 1024 ||
		base64.RawURLEncoding.EncodeToString(proof) != encoded ||
		base64.RawURLEncoding.EncodeToString(tag) != signature {
		return observation, false
	}
	parts := strings.Split(string(proof), "\n")
	if len(parts) != 10 || parts[0] != "hookstride-bearer-edge-v1" ||
		parts[1] != expectedHost || parts[2] != http.MethodPost ||
		parts[3] != r.URL.EscapedPath() || parts[4] != sourceID ||
		!canonicalPositiveIDPattern.MatchString(parts[5]) ||
		!bearerNoncePattern.MatchString(parts[6]) ||
		parts[8] != provider {
		return observation, false
	}
	stamp, err := strconv.ParseInt(parts[5], 10, 64)
	if err != nil || stamp < now.Unix()-30 || stamp > now.Unix()+5 {
		return observation, false
	}
	digest := sha256.Sum256(raw)
	credential, credentialOK := bearerCredentialBinding(provider, r.Header, key)
	if parts[7] != hex.EncodeToString(digest[:]) || !credentialOK ||
		!hmac.Equal([]byte(parts[9]), []byte(credential)) {
		return observation, false
	}
	mac := hmac.New(sha256.New, key)
	mac.Write(proof)
	if !hmac.Equal(tag, mac.Sum(nil)) {
		return observation, false
	}
	// The later restricted admission transaction must bind this nonce and
	// proof digest to its exact canonical provider receipt. No independent
	// debit or source readiness can be inferred from this helper alone.
	return bearerEdgeObservation{nonce: parts[6], proofDigest: sha256.Sum256(proof)}, true
}

// Reject duplicate object keys at every nesting level before interpreting
// provider identity or routing fields. Preserve the original byte string.
func validateBearerJSON(decoder *json.Decoder, depth int) error {
	if depth > 128 {
		return errors.New("provider JSON nesting exceeds limit")
	}
	value, err := decoder.Token()
	if err != nil {
		return err
	}
	delimiter, composite := value.(json.Delim)
	if !composite {
		return nil
	}
	switch delimiter {
	case '{':
		seen := make(map[string]bool)
		for decoder.More() {
			name, err := decoder.Token()
			key, ok := name.(string)
			if err != nil || !ok || seen[key] {
				return errors.New("ambiguous provider JSON object")
			}
			seen[key] = true
			if err := validateBearerJSON(decoder, depth+1); err != nil {
				return err
			}
		}
	case '[':
		for decoder.More() {
			if err := validateBearerJSON(decoder, depth+1); err != nil {
				return err
			}
		}
	default:
		return errors.New("invalid provider JSON delimiter")
	}
	_, err = decoder.Token()
	return err
}

func exactBearerCredential(provider, configured string, headers http.Header) bool {
	var supplied string
	var ok bool
	switch provider {
	case "telegram":
		supplied, ok = singleBearerHeader(headers, "X-Telegram-Bot-Api-Secret-Token")
		if !ok || !telegramTokenPattern.MatchString(configured) ||
			!telegramTokenPattern.MatchString(supplied) {
			return false
		}
	case "chargebee":
		supplied, ok = singleBearerHeader(headers, "Authorization")
		if !ok || len(configured) > 1024 || !strings.HasPrefix(configured, "Basic ") {
			return false
		}
		encoded := strings.TrimPrefix(configured, "Basic ")
		decoded, err := base64.StdEncoding.Strict().DecodeString(encoded)
		user, password, found := strings.Cut(string(decoded), ":")
		if err != nil || !found || user == "" || password == "" ||
			!utf8.Valid(decoded) || strings.ContainsFunc(string(decoded), func(r rune) bool {
				return r < 32 || r == 127
			}) || base64.StdEncoding.EncodeToString(decoded) != encoded {
			return false
		}
	default:
		return false
	}
	// The configured credential is bound to the already authenticated source
	// snapshot by the caller. Never accept a different provider's credential.
	return hmac.Equal([]byte(configured), []byte(supplied))
}

func verifyBearerProviderNotification(
	r *http.Request, sourceID, provider, configured, expectedHost string,
	edgeKey, raw []byte, now time.Time,
) (bearerEdgeNotification, error) {
	var result bearerEdgeNotification
	observed, verified := verifyBearerEdgeProof(r, sourceID, provider, expectedHost, edgeKey, raw, now)
	if !verified || !exactBearerCredential(provider, configured, r.Header) {
		return result, errors.New("provider transport or credential unavailable")
	}
	if !utf8.Valid(raw) {
		return result, errors.New("invalid provider JSON")
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err := validateBearerJSON(decoder, 0); err != nil {
		return result, errors.New("ambiguous provider JSON")
	}
	if _, err := decoder.Token(); err != io.EOF {
		return result, errors.New("invalid trailing provider JSON")
	}
	var fields map[string]json.RawMessage
	if json.Unmarshal(raw, &fields) != nil || fields == nil {
		return result, errors.New("expected provider JSON object")
	}
	switch provider {
	case "telegram":
		key := string(fields["update_id"])
		if !canonicalPositiveIDPattern.MatchString(key) {
			return result, errors.New("invalid Telegram update identity")
		}
		if _, err := strconv.ParseInt(key, 10, 64); err != nil {
			return result, errors.New("invalid Telegram update identity")
		}
		result.key, result.eventType = key, "telegram.update"
	case "chargebee":
		if json.Unmarshal(fields["id"], &result.key) != nil ||
			!chargebeeEventIDPattern.MatchString(result.key) ||
			json.Unmarshal(fields["event_type"], &result.eventType) != nil ||
			result.eventType == "" || len(result.eventType) > 160 ||
			strings.ContainsFunc(result.eventType, func(r rune) bool { return r < 32 || r > 126 }) {
			return result, errors.New("invalid Chargebee event identity")
		}
	default:
		return result, errors.New("unsupported bearer provider")
	}
	result.fingerprint = sha256.Sum256(raw)
	result.rawBytes = len(raw)
	result.edgeNonce, result.edgeProofDigest = observed.nonce, observed.proofDigest
	return result, nil
}
