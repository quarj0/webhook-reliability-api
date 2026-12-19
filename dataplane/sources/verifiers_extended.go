package sources

import (
	"crypto"
	"crypto/ecdsa"
	"crypto/hmac"
	"crypto/rsa"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"hash/crc32"
	"net/http"
	"net/url"
	"sort"
	"strings"
	"time"
)

// verifyHMACConcatTS verifies HMAC({timestamp}{raw_body}) with no separator.
// Supports both RFC 3339 timestamps (Zendesk) and Unix integer seconds.
func verifyHMACConcatTS(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	rawTS := strings.TrimSpace(headers.Get(spec.TimestampHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	if rawTS == "" {
		return ErrInvalidTimestamp
	}

	var tsUnix int64
	if parsed, err := time.Parse(time.RFC3339Nano, rawTS); err == nil {
		tsUnix = parsed.Unix()
	} else if parsed, err := time.Parse(time.RFC3339, rawTS); err == nil {
		tsUnix = parsed.Unix()
	} else {
		n, err := parseUnixTimestamp(rawTS)
		if err != nil {
			return err
		}
		tsUnix = n
	}
	if err := checkSkew(tsUnix, spec.TimestampTolerance, now); err != nil {
		return err
	}

	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(rawTS))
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

// verifyHMACURLBody verifies HMAC({notificationURL}{raw_body}) using the
// notification URL injected via NotificationURLHeader by the ingress layer.
func verifyHMACURLBody(spec ProviderSpec, secret string, headers http.Header, body []byte) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	notificationURL := strings.TrimSpace(headers.Get(NotificationURLHeader))
	if notificationURL == "" {
		return ErrInvalidSignature
	}
	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(notificationURL))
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

// verifyPayPalRSA verifies PayPal asymmetric webhook signatures offline (no HTTP fetch / zero SSRF).
// Expected secret format: "<webhook_id>\n<PEM X.509 certificate or PKIX RSA public key>".
// The ingestion layer is responsible for fetching/caching the cert from an allowlisted PayPal host.
func verifyPayPalRSA(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	webhookID, pemData, ok := strings.Cut(strings.TrimSpace(secret), "\n")
	webhookID = strings.TrimSpace(webhookID)
	pemData = strings.TrimSpace(pemData)
	if !ok || webhookID == "" || pemData == "" {
		return ErrMissingSecret
	}

	txID := strings.TrimSpace(headers.Get("PAYPAL-TRANSMISSION-ID"))
	txTime := strings.TrimSpace(headers.Get("PAYPAL-TRANSMISSION-TIME"))
	txSig := strings.TrimSpace(headers.Get("PAYPAL-TRANSMISSION-SIG"))
	authAlgo := strings.TrimSpace(headers.Get("PAYPAL-AUTH-ALGO"))
	if txID == "" || txTime == "" || txSig == "" {
		return ErrMissingSignature
	}
	if authAlgo != "" && !strings.EqualFold(authAlgo, "SHA256withRSA") {
		return ErrUnsupportedScheme
	}

	parsedTime, err := time.Parse(time.RFC3339, txTime)
	if err != nil {
		return ErrInvalidTimestamp
	}
	if err := checkSkew(parsedTime.Unix(), spec.TimestampTolerance, now); err != nil {
		return err
	}

	pubKey, err := parseRSAPublicKeyPEM([]byte(pemData))
	if err != nil {
		return ErrMissingSecret
	}
	sigBytes, err := base64.StdEncoding.DecodeString(txSig)
	if err != nil {
		return ErrInvalidSignature
	}

	crc := crc32.ChecksumIEEE(body)
	message := fmt.Sprintf("%s|%s|%s|%d", txID, txTime, webhookID, crc)
	digest := sha256.Sum256([]byte(message))
	if err := rsa.VerifyPKCS1v15(pubKey, crypto.SHA256, digest[:], sigBytes); err != nil {
		return ErrInvalidSignature
	}
	return nil
}

func parseRSAPublicKeyPEM(data []byte) (*rsa.PublicKey, error) {
	block, _ := pem.Decode(data)
	if block == nil {
		return nil, ErrMissingSecret
	}
	if cert, err := x509.ParseCertificate(block.Bytes); err == nil {
		if pub, ok := cert.PublicKey.(*rsa.PublicKey); ok {
			return pub, nil
		}
		return nil, ErrMissingSecret
	}
	pubAny, err := x509.ParsePKIXPublicKey(block.Bytes)
	if err != nil {
		return nil, ErrMissingSecret
	}
	pub, ok := pubAny.(*rsa.PublicKey)
	if !ok {
		return nil, ErrMissingSecret
	}
	return pub, nil
}

// verifyHMACBodySuffixTS verifies HMAC({raw_body}{timestamp}) with no separator (e.g. Klaviyo).
func verifyHMACBodySuffixTS(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	rawTS := strings.TrimSpace(headers.Get(spec.TimestampHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	if rawTS == "" {
		return ErrInvalidTimestamp
	}

	var tsUnix int64
	if parsed, err := time.Parse(time.RFC3339Nano, rawTS); err == nil {
		tsUnix = parsed.Unix()
	} else if parsed, err := time.Parse(time.RFC3339, rawTS); err == nil {
		tsUnix = parsed.Unix()
	} else {
		n, err := parseUnixTimestamp(rawTS)
		if err != nil {
			return err
		}
		tsUnix = n
	}
	if err := checkSkewUnit(tsUnix, spec.TimestampTolerance, now, spec.TimestampInMillis && len(rawTS) >= 13 && rawTS[0] >= '0' && rawTS[0] <= '9'); err != nil {
		return err
	}

	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write(body)
	_, _ = mac.Write([]byte(rawTS))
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

// verifySendGridECDSA verifies Twilio SendGrid Event Webhook ECDSA P-256 signatures.
// Secret may be either a PEM-encoded PKIX public key or raw base64-encoded PKIX DER bytes.
func verifySendGridECDSA(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	sigB64 := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	rawTS := strings.TrimSpace(headers.Get(spec.TimestampHeader))
	if sigB64 == "" || rawTS == "" {
		return ErrMissingSignature
	}
	ts, err := parseUnixTimestamp(rawTS)
	if err != nil {
		return err
	}
	if err := checkSkew(ts, spec.TimestampTolerance, now); err != nil {
		return err
	}

	pubKey, err := parseECDSAPublicKey(secret)
	if err != nil {
		return ErrMissingSecret
	}
	sigBytes, err := base64.StdEncoding.DecodeString(sigB64)
	if err != nil {
		return ErrInvalidSignature
	}

	h := sha256.New()
	_, _ = h.Write([]byte(rawTS))
	_, _ = h.Write(body)
	digest := h.Sum(nil)
	if !ecdsa.VerifyASN1(pubKey, digest, sigBytes) {
		return ErrInvalidSignature
	}
	return nil
}

func parseECDSAPublicKey(raw string) (*ecdsa.PublicKey, error) {
	raw = strings.TrimSpace(raw)
	var der []byte
	if block, _ := pem.Decode([]byte(raw)); block != nil {
		der = block.Bytes
	} else {
		decoded, err := base64.StdEncoding.DecodeString(raw)
		if err != nil {
			return nil, ErrMissingSecret
		}
		der = decoded
	}
	pubAny, err := x509.ParsePKIXPublicKey(der)
	if err != nil {
		return nil, ErrMissingSecret
	}
	pub, ok := pubAny.(*ecdsa.PublicKey)
	if !ok {
		return nil, ErrMissingSecret
	}
	return pub, nil
}

// verifyMercadoPagoManifest verifies Mercado Pago x-signature (ts=<ms>,v1=<hex>)
// over manifest "id:{data.id};request-id:{x-request-id};ts:{ts};", omitting empty values.
func verifyMercadoPagoManifest(spec ProviderSpec, secret string, headers http.Header, now time.Time) error {
	headerVal := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if headerVal == "" {
		return ErrMissingSignature
	}

	var rawTS, sig string
	for _, part := range strings.Split(headerVal, ",") {
		k, v, ok := strings.Cut(strings.TrimSpace(part), "=")
		if !ok {
			continue
		}
		k = strings.TrimSpace(k)
		v = strings.TrimSpace(v)
		if k == "ts" {
			rawTS = v
		} else if k == "v1" {
			sig = strings.ToLower(v)
		}
	}
	if rawTS == "" || sig == "" {
		return ErrMissingSignature
	}
	ts, err := parseUnixTimestamp(rawTS)
	if err != nil {
		return err
	}
	if err := checkSkewUnit(ts, spec.TimestampTolerance, now, len(rawTS) >= 13); err != nil {
		return err
	}

	dataID := strings.TrimSpace(headers.Get(DataIDHeader))
	reqID := strings.TrimSpace(headers.Get("X-Request-Id"))
	var b strings.Builder
	if dataID != "" {
		b.WriteString("id:")
		b.WriteString(strings.ToLower(dataID))
		b.WriteByte(';')
	}
	if reqID != "" {
		b.WriteString("request-id:")
		b.WriteString(reqID)
		b.WriteByte(';')
	}
	b.WriteString("ts:")
	b.WriteString(rawTS)
	b.WriteByte(';')

	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(b.String()))
	expected := strings.ToLower(encodeMAC(mac.Sum(nil), EncodingHex))
	if !constantTimeEqualString(expected, sig) {
		return ErrInvalidSignature
	}
	return nil
}

type mailgunPayload struct {
	Signature struct {
		Timestamp string `json:"timestamp"`
		Token     string `json:"token"`
		Signature string `json:"signature"`
	} `json:"signature"`
}

// verifyMailgunBody verifies Mailgun event webhooks using signature.timestamp + signature.token.
func verifyMailgunBody(spec ProviderSpec, secret string, body []byte, now time.Time) error {
	var p mailgunPayload
	if err := json.Unmarshal(body, &p); err != nil {
		return ErrInvalidSignature
	}
	rawTS := strings.TrimSpace(p.Signature.Timestamp)
	token := p.Signature.Token
	supplied := strings.ToLower(strings.TrimSpace(p.Signature.Signature))
	if rawTS == "" || token == "" || supplied == "" {
		return ErrMissingSignature
	}
	ts, err := parseUnixTimestamp(rawTS)
	if err != nil {
		return err
	}
	if err := checkSkew(ts, spec.TimestampTolerance, now); err != nil {
		return err
	}

	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(rawTS))
	_, _ = mac.Write([]byte(token))
	expected := strings.ToLower(encodeMAC(mac.Sum(nil), EncodingHex))
	if !constantTimeEqualString(expected, supplied) {
		return ErrInvalidSignature
	}
	return nil
}

// verifyHubSpotV3 verifies HubSpot v3 signatures:
// base64(HMAC-SHA256(clientSecret, method + uri + rawBody + timestampMs)).
func verifyHubSpotV3(spec ProviderSpec, secret string, headers http.Header, body []byte, now time.Time) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	rawTS := strings.TrimSpace(headers.Get(spec.TimestampHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	ts, err := parseUnixTimestamp(rawTS)
	if err != nil {
		return err
	}
	if err := checkSkewUnit(ts, spec.TimestampTolerance, now, spec.TimestampInMillis); err != nil {
		return err
	}
	uri := strings.TrimSpace(headers.Get(NotificationURLHeader))
	if uri == "" {
		return ErrInvalidSignature
	}
	method := strings.ToUpper(strings.TrimSpace(headers.Get(HTTPMethodHeader)))
	if method == "" {
		method = http.MethodPost
	}

	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(method))
	_, _ = mac.Write([]byte(uri))
	_, _ = mac.Write(body)
	_, _ = mac.Write([]byte(rawTS))
	expected := encodeMAC(mac.Sum(nil), EncodingBase64)
	if !constantTimeEqualString(expected, supplied) {
		return ErrInvalidSignature
	}
	return nil
}

// verifyTwilioHMAC verifies X-Twilio-Signature: base64(HMAC-SHA1(authToken, url + sorted form params)).
// For JSON requests (where bodySHA256 is in the URL query string), only the URL is signed.
func verifyTwilioHMAC(spec ProviderSpec, secret string, headers http.Header, body []byte) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	targetURL := strings.TrimSpace(headers.Get(NotificationURLHeader))
	if targetURL == "" {
		return ErrInvalidSignature
	}

	var b strings.Builder
	b.WriteString(targetURL)
	ct := strings.ToLower(headers.Get("Content-Type"))
	if strings.Contains(ct, "application/x-www-form-urlencoded") && len(body) > 0 {
		vals, err := url.ParseQuery(string(body))
		if err != nil {
			return ErrInvalidSignature
		}
		keys := make([]string, 0, len(vals))
		for k := range vals {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			sort.Strings(vals[k])
			for _, v := range vals[k] {
				b.WriteString(k)
				b.WriteString(v)
			}
		}
	}

	mac, err := newHMAC(HashSHA1, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write([]byte(b.String()))
	expected := encodeMAC(mac.Sum(nil), EncodingBase64)
	if !constantTimeEqualString(expected, supplied) {
		return ErrInvalidSignature
	}
	return nil
}

// verifyAdyenHeader verifies Adyen header-signed webhooks (Platforms, Management, Recurring)
// where hmacsignature is base64(HMAC-SHA256(hexDecode(key), rawBody)).
func verifyAdyenHeader(spec ProviderSpec, secret string, headers http.Header, body []byte) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	keyBytes, err := hex.DecodeString(strings.TrimSpace(secret))
	if err != nil || len(keyBytes) == 0 {
		return ErrMissingSecret
	}
	mac, err := newHMAC(HashSHA256, keyBytes)
	if err != nil {
		return err
	}
	_, _ = mac.Write(body)
	expected := encodeMAC(mac.Sum(nil), EncodingBase64)
	if !constantTimeEqualString(expected, supplied) {
		return ErrInvalidSignature
	}
	return nil
}

type netlifyJWSClaims struct {
	Iss    string `json:"iss"`
	SHA256 string `json:"sha256"`
}

// verifyNetlifyJWS verifies Netlify's X-Webhook-Signature HS256 JWS without external JWT dependencies.
func verifyNetlifyJWS(spec ProviderSpec, secret string, headers http.Header, body []byte) error {
	token := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if token == "" {
		return ErrMissingSignature
	}
	parts := strings.Split(token, ".")
	if len(parts) != 3 {
		return ErrInvalidSignature
	}
	signingInput := parts[0] + "." + parts[1]
	mac := hmac.New(sha256.New, []byte(secret))
	_, _ = mac.Write([]byte(signingInput))
	expectedSig := base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	if !constantTimeEqualString(expectedSig, parts[2]) {
		return ErrInvalidSignature
	}

	headerBytes, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		return ErrInvalidSignature
	}
	var hdr struct {
		Alg string `json:"alg"`
	}
	if err := json.Unmarshal(headerBytes, &hdr); err != nil || hdr.Alg != "HS256" {
		return ErrInvalidSignature
	}

	claimBytes, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		return ErrInvalidSignature
	}
	var claims netlifyJWSClaims
	if err := json.Unmarshal(claimBytes, &claims); err != nil {
		return ErrInvalidSignature
	}
	if claims.Iss != "netlify" {
		return ErrInvalidSignature
	}
	bodySum := sha256.Sum256(body)
	expectedBodyHex := hex.EncodeToString(bodySum[:])
	if !constantTimeEqualString(expectedBodyHex, strings.ToLower(strings.TrimSpace(claims.SHA256))) {
		return ErrInvalidSignature
	}
	return nil
}

// verifyHMACBodyURL verifies HMAC({raw_body}{callbackURL}) using NotificationURLHeader (e.g. Trello).
func verifyHMACBodyURL(spec ProviderSpec, secret string, headers http.Header, body []byte) error {
	supplied := strings.TrimSpace(headers.Get(spec.SignatureHeader))
	if supplied == "" {
		return ErrMissingSignature
	}
	callbackURL := strings.TrimSpace(headers.Get(NotificationURLHeader))
	if callbackURL == "" {
		return ErrInvalidSignature
	}
	mac, err := newHMAC(spec.Hash, []byte(secret))
	if err != nil {
		return err
	}
	_, _ = mac.Write(body)
	_, _ = mac.Write([]byte(callbackURL))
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

// verifyFigmaPasscode verifies Figma's JSON body "passcode" field in constant time.
func verifyFigmaPasscode(secret string, body []byte) error {
	var p struct {
		Passcode string `json:"passcode"`
	}
	if err := json.Unmarshal(body, &p); err != nil {
		return ErrInvalidSignature
	}
	if p.Passcode == "" {
		return ErrMissingSignature
	}
	if !constantTimeEqualString(secret, p.Passcode) {
		return ErrInvalidSignature
	}
	return nil
}

// verifyBraintreeForm verifies Braintree form-encoded webhooks (bt_signature & bt_payload).
// bt_signature contains one or more "&"-separated "<publicKey>|<hexHMAC>" pairs, where the
// HMAC-SHA1 key is SHA1(privateKey) and the signed message is bt_payload.
func verifyBraintreeForm(privateKey string, body []byte) error {
	vals, err := url.ParseQuery(string(body))
	if err != nil {
		return ErrInvalidSignature
	}
	btSig := strings.TrimSpace(vals.Get("bt_signature"))
	btPayload := vals.Get("bt_payload")
	if btSig == "" || btPayload == "" {
		return ErrMissingSignature
	}

	keyHash := sha1.Sum([]byte(privateKey))
	mac := hmac.New(sha1.New, keyHash[:])
	_, _ = mac.Write([]byte(btPayload))
	expected := hex.EncodeToString(mac.Sum(nil))

	for _, pair := range strings.Split(btSig, "&") {
		_, sigHex, ok := strings.Cut(pair, "|")
		if !ok || sigHex == "" {
			continue
		}
		if constantTimeEqualString(expected, strings.ToLower(strings.TrimSpace(sigHex))) {
			return nil
		}
	}
	return ErrInvalidSignature
}
