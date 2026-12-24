package sources

import (
	"bytes"
	"crypto"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/hmac"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/sha512"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/pem"
	"errors"
	"fmt"
	"hash/crc32"
	"net/http"
	"strconv"
	"strings"
	"testing"
	"time"
)

// Every positive fixture must also refuse an unrelated credential. Only
// schemes that actually bind raw bytes are challenged with an added byte;
// token, query, canonical form and special envelope contracts are not
// misrepresented as signing every byte of the body.
func verifyFixture(t *testing.T, reg *Registry, slug, secret string, headers http.Header,
	body []byte, now time.Time,
) error {
	t.Helper()
	err := reg.Verify(slug, secret, headers, body, now)
	if err != nil {
		return err
	}
	spec, ok := reg.Get(slug)
	if !ok {
		t.Fatalf("%s accepted without a registered verifier", slug)
	}
	wrong := "unrelated-fixture-credential-93"
	// Use correctly formatted alternative credentials rather than relying on
	// parser rejection for key encodings or public-key schemes where possible.
	if spec.Base64DecodeSecret {
		wrong = spec.SecretPrefixToStrip + base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{37}, 32))
	}
	switch spec.Scheme {
	case SchemeSharedSecretHdr:
		if strings.HasPrefix(secret, "Basic ") {
			wrong = "Basic " + base64.StdEncoding.EncodeToString([]byte("unrelated:fixture"))
		} else if strings.HasPrefix(secret, "Bearer ") {
			wrong = "Bearer " + wrong
		}
	case SchemeAdyenHeader:
		wrong = hex.EncodeToString(bytes.Repeat([]byte{37}, 32))
	case SchemeEd25519Timestamp, SchemeTelnyxEd25519:
		alternate := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{37}, ed25519.SeedSize))
		pub := alternate.Public().(ed25519.PublicKey)
		wrong = hex.EncodeToString(pub)
		if spec.Scheme == SchemeTelnyxEd25519 {
			wrong = base64.StdEncoding.EncodeToString(pub)
		}
	case SchemeSendGridECDSA:
		alternate, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
		if err != nil {
			t.Fatal(err)
		}
		der, err := x509.MarshalPKIXPublicKey(&alternate.PublicKey)
		if err != nil {
			t.Fatal(err)
		}
		wrong = base64.StdEncoding.EncodeToString(der)
	case SchemePayPalRSA:
		alternate, err := rsa.GenerateKey(rand.Reader, 2048)
		if err != nil {
			t.Fatal(err)
		}
		webhookID, _, _ := strings.Cut(secret, "\n")
		der, err := x509.MarshalPKIXPublicKey(&alternate.PublicKey)
		if err != nil {
			t.Fatal(err)
		}
		wrong = webhookID + "\n" + string(pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: der}))
	}
	if wrong == secret {
		t.Fatalf("%s wrong-credential fixture accidentally matches", slug)
	}
	if err := reg.Verify(slug, wrong, headers, body, now); err == nil {
		t.Fatalf("%s accepted an unrelated credential", slug)
	}
	switch spec.Scheme {
	case SchemeHMACBody, SchemeHMACPrefixedTS, SchemeKVTimestampHMAC,
		SchemeStandardWebhooks, SchemeEd25519Timestamp, SchemeVersionedListHMAC,
		SchemeHMACConcatTS, SchemeHMACURLBody, SchemeHMACBodySuffixTS,
		SchemeSendGridECDSA, SchemeHubSpotV3, SchemeHMACBodyURL,
		SchemeRecurlySignature, SchemeTelnyxEd25519, SchemePersonaSignature,
		SchemeSumsubDigest, SchemeCloudinarySignature, SchemeAdyenHeader,
		SchemePayPalRSA, SchemeNetlifyJWS:
		tampered := append(append([]byte(nil), body...), ' ')
		if err := reg.Verify(slug, secret, headers, tampered, now); err == nil {
			t.Fatalf("%s accepted a modification to authenticated raw bytes", slug)
		}
	}
	return nil
}

func hmacSHA1Hex(secret string, data []byte) string {
	m := hmac.New(sha1.New, []byte(secret))
	m.Write(data)
	return hex.EncodeToString(m.Sum(nil))
}

func TestCatalogPaymentsAndDev(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0)
	ts := strconv.FormatInt(now.Unix(), 10)
	body := []byte(`{"id":"evt_2","type":"order.created"}`)
	secret := "wave2_test_secret"

	// Lemon Squeezy, Coinbase Commerce, Sentry (raw-body HMAC-SHA256 hex)
	for _, tc := range [][2]string{
		{"lemon_squeezy", "X-Signature"},
		{"coinbase_commerce", "X-CC-Webhook-Signature"},
		{"sentry", "Sentry-Hook-Signature"},
	} {
		h := http.Header{}
		h.Set(tc[1], hmacHex(HashSHA256, secret, body))
		if err := verifyFixture(t, reg, tc[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", tc[0], err)
		}
		if err := verifyFixture(t, reg, tc[0], secret, h, []byte(`{"tampered":true}`), now); !errors.Is(err, ErrInvalidSignature) {
			t.Fatalf("%s tampered expected ErrInvalidSignature, got %v", tc[0], err)
		}
	}

	// Bitbucket Cloud (sha256=<hex>)
	h := http.Header{}
	h.Set("X-Hub-Signature", "sha256="+hmacHex(HashSHA256, secret, body))
	if err := verifyFixture(t, reg, "bitbucket", secret, h, body, now); err != nil {
		t.Fatalf("bitbucket valid failed: %v", err)
	}

	// Vercel (HMAC-SHA1 hex)
	h = http.Header{}
	h.Set("X-Vercel-Signature", hmacSHA1Hex(secret, body))
	if err := verifyFixture(t, reg, "vercel", secret, h, body, now); err != nil {
		t.Fatalf("vercel valid failed: %v", err)
	}

	// Intercom (sha1=<hex>)
	h = http.Header{}
	h.Set("X-Hub-Signature", "sha1="+hmacSHA1Hex(secret, body))
	if err := verifyFixture(t, reg, "intercom", secret, h, body, now); err != nil {
		t.Fatalf("intercom valid failed: %v", err)
	}

	// PagerDuty v3 (comma-separated v1=<hex> with rotation)
	pdSig := hmacHex(HashSHA256, secret, body)
	h = http.Header{}
	h.Set("X-PagerDuty-Signature", "v0=ignored, v1=0000dead, v1="+pdSig)
	if err := verifyFixture(t, reg, "pagerduty", secret, h, body, now); err != nil {
		t.Fatalf("pagerduty rotation valid failed: %v", err)
	}
	h.Set("X-PagerDuty-Signature", "v0=ignored v1=0000dead v1="+pdSig)
	if err := verifyFixture(t, reg, "pagerduty", secret, h, body, now); err != nil {
		t.Fatalf("pagerduty space-delimited signatures failed: %v", err)
	}
	h.Set("X-PagerDuty-Signature", "v0=ignored")
	if err := verifyFixture(t, reg, "pagerduty", secret, h, body, now); !errors.Is(err, ErrMissingSignature) {
		t.Fatalf("pagerduty missing v1 expected ErrMissingSignature, got %v", err)
	}

	// Resend, Clerk (Svix-Id / Svix-Timestamp / Svix-Signature)
	rawKey := []byte("abcdef0123456789abcdef0123456789")
	whsec := "whsec_" + base64.StdEncoding.EncodeToString(rawKey)
	msgID := "msg_wave2_test"
	swSig := hmacB64(rawKey, append([]byte(msgID+"."+ts+"."), body...))
	for _, slug := range []string{"resend", "clerk"} {
		h = http.Header{}
		h.Set("Svix-Id", msgID)
		h.Set("Svix-Timestamp", ts)
		h.Set("Svix-Signature", "v1,oldsig v1,"+swSig)
		if err := verifyFixture(t, reg, slug, whsec, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", slug, err)
		}
	}
}

func TestCatalogSaaSAndCloud(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0)
	ts := strconv.FormatInt(now.Unix(), 10)
	body := []byte(`{"id":"evt_3","type":"deploy_ended"}`)
	secret := "wave3_test_secret"

	// Calendly (t=,v1= with 180s skew)
	h := http.Header{}
	csig := hmacHex(HashSHA256, secret, append([]byte(ts+"."), body...))
	h.Set("Calendly-Webhook-Signature", fmt.Sprintf("t=%s,v1=%s", ts, csig))
	if err := verifyFixture(t, reg, "calendly", secret, h, body, now); err != nil {
		t.Fatalf("calendly valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "calendly", secret, h, body, now.Add(181*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("calendly skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Mux (t=,v1= with 300s skew)
	h = http.Header{}
	h.Set("Mux-Signature", fmt.Sprintf("t=%s,v1=%s", ts, csig))
	if err := verifyFixture(t, reg, "mux", secret, h, body, now); err != nil {
		t.Fatalf("mux valid failed: %v", err)
	}

	// Typeform (sha256=<base64>)
	h = http.Header{}
	h.Set("Typeform-Signature", "sha256="+hmacB64([]byte(secret), body))
	if err := verifyFixture(t, reg, "typeform", secret, h, body, now); err != nil {
		t.Fatalf("typeform valid failed: %v", err)
	}

	// WooCommerce & DocuSign (raw base64 HMAC-SHA256)
	for _, tc := range [][2]string{
		{"woocommerce", "X-WC-Webhook-Signature"},
		{"docusign", "X-Docusign-Signature-1"},
	} {
		h = http.Header{}
		h.Set(tc[1], hmacB64([]byte(secret), body))
		if err := verifyFixture(t, reg, tc[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", tc[0], err)
		}
	}

	// Webflow (X-Webflow-Timestamp + ":" + body)
	h = http.Header{}
	h.Set("X-Webflow-Timestamp", ts)
	h.Set("X-Webflow-Signature", hmacHex(HashSHA256, secret, append([]byte(ts+":"), body...)))
	if err := verifyFixture(t, reg, "webflow", secret, h, body, now); err != nil {
		t.Fatalf("webflow valid failed: %v", err)
	}

	// Zoom (v0:{ts}:{body})
	h = http.Header{}
	h.Set("X-Zm-Request-Timestamp", ts)
	h.Set("X-Zm-Signature", "v0="+hmacHex(HashSHA256, secret, append([]byte("v0:"+ts+":"), body...)))
	if err := verifyFixture(t, reg, "zoom", secret, h, body, now); err != nil {
		t.Fatalf("zoom valid failed: %v", err)
	}

	// Asana (raw hex HMAC-SHA256)
	h = http.Header{}
	h.Set("X-Hook-Signature", hmacHex(HashSHA256, secret, body))
	if err := verifyFixture(t, reg, "asana", secret, h, body, now); err != nil {
		t.Fatalf("asana valid failed: %v", err)
	}

	// CircleCI (v1=<hex> list)
	h = http.Header{}
	h.Set("Circleci-Signature", "v1="+hmacHex(HashSHA256, secret, body))
	if err := verifyFixture(t, reg, "circleci", secret, h, body, now); err != nil {
		t.Fatalf("circleci valid failed: %v", err)
	}

	// Render & Dodo Payments (Standard Webhooks)
	rawKey := []byte("0123456789abcdef0123456789abcdef")
	whsec := "whsec_" + base64.StdEncoding.EncodeToString(rawKey)
	msgID := "evt_wave3_sw"
	swSig := hmacB64(rawKey, append([]byte(msgID+"."+ts+"."), body...))
	for _, slug := range []string{"render", "dodo_payments"} {
		h = http.Header{}
		h.Set("Webhook-Id", msgID)
		h.Set("Webhook-Timestamp", ts)
		h.Set("Webhook-Signature", "v1,"+swSig)
		if err := verifyFixture(t, reg, slug, whsec, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", slug, err)
		}
	}
}

func hmacB64URL(key, payload []byte) string {
	m := hmac.New(sha256.New, key)
	_, _ = m.Write(payload)
	return base64.RawURLEncoding.EncodeToString(m.Sum(nil))
}

func TestCatalogIdentityAndData(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0)
	ts := strconv.FormatInt(now.Unix(), 10)
	tsMs := strconv.FormatInt(now.UnixMilli(), 10)
	body := []byte(`{"id":"evt_4","type":"record.updated"}`)
	secret := "wave4_test_secret"

	// WorkOS (t=<ms>, v1=<hex>)
	h := http.Header{}
	wsSig := hmacHex(HashSHA256, secret, append([]byte(tsMs+"."), body...))
	h.Set("WorkOS-Signature", fmt.Sprintf("t=%s, v1=%s", tsMs, wsSig))
	if err := verifyFixture(t, reg, "workos", secret, h, body, now); err != nil {
		t.Fatalf("workos valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "workos", secret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("workos skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Sanity (t=<ms>,v1=<base64url>)
	h = http.Header{}
	snSig := hmacB64URL([]byte(secret), append([]byte(tsMs+"."), body...))
	h.Set("Sanity-Webhook-Signature", fmt.Sprintf("t=%s,v1=%s", tsMs, snSig))
	if err := verifyFixture(t, reg, "sanity", secret, h, body, now); err != nil {
		t.Fatalf("sanity valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "sanity", secret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("sanity skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Cal.com, ClickUp, Alchemy (raw hex HMAC-SHA256 over body)
	for _, tc := range [][2]string{
		{"cal_com", "X-Cal-Signature-256"},
		{"clickup", "X-Signature"},
		{"alchemy", "X-Alchemy-Signature"},
	} {
		h = http.Header{}
		h.Set(tc[1], hmacHex(HashSHA256, secret, body))
		if err := verifyFixture(t, reg, tc[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", tc[0], err)
		}
	}

	// Notion (sha256=<hex> over raw body)
	h = http.Header{}
	h.Set("X-Notion-Signature", "sha256="+hmacHex(HashSHA256, secret, body))
	if err := verifyFixture(t, reg, "notion", secret, h, body, now); err != nil {
		t.Fatalf("notion valid failed: %v", err)
	}

	// Airtable (hmac-sha256=<hex> keyed with base64-decoded macSecretBase64)
	rawAirtableKey := []byte("airtable_raw_32byte_mac_key_0001")
	b64AirtableKey := base64.StdEncoding.EncodeToString(rawAirtableKey)
	mac := hmac.New(sha256.New, rawAirtableKey)
	_, _ = mac.Write(body)
	h = http.Header{}
	h.Set("X-Airtable-Content-MAC", fmt.Sprintf("hmac-sha256=%x", mac.Sum(nil)))
	if err := verifyFixture(t, reg, "airtable", b64AirtableKey, h, body, now); err != nil {
		t.Fatalf("airtable valid failed: %v", err)
	}

	// Customer.io (v0:{ts}:{body}, raw hex in X-CIO-Signature)
	h = http.Header{}
	h.Set("X-CIO-Timestamp", ts)
	h.Set("X-CIO-Signature", hmacHex(HashSHA256, secret, append([]byte("v0:"+ts+":"), body...)))
	if err := verifyFixture(t, reg, "customer_io", secret, h, body, now); err != nil {
		t.Fatalf("customer_io valid failed: %v", err)
	}

	// Replicate, Polar, Loops (Standard Webhooks)
	rawKey := []byte("0123456789abcdef0123456789abcdef")
	whsec := "whsec_" + base64.StdEncoding.EncodeToString(rawKey)
	msgID := "evt_wave4_sw"
	swSig := hmacB64(rawKey, append([]byte(msgID+"."+ts+"."), body...))
	for _, slug := range []string{"replicate", "polar", "loops"} {
		h = http.Header{}
		h.Set("Webhook-Id", msgID)
		h.Set("Webhook-Timestamp", ts)
		h.Set("Webhook-Signature", "v1,"+swSig)
		if err := verifyFixture(t, reg, slug, whsec, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", slug, err)
		}
	}
}

func TestCatalogEnterprise(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0).UTC()
	ts := strconv.FormatInt(now.Unix(), 10)
	tsRFC := now.Format(time.RFC3339)
	body := []byte(`{"id":"evt_5","event_type":"PAYMENT.CAPTURE.COMPLETED"}`)
	secret := "wave5_test_secret"

	// PayPal (offline RSA-SHA256 over id|time|webhookID|crc32(body))
	priv, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("rsa keygen failed: %v", err)
	}
	pubDER, err := x509.MarshalPKIXPublicKey(&priv.PublicKey)
	if err != nil {
		t.Fatalf("marshal pubkey failed: %v", err)
	}
	pubPEM := pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: pubDER})
	txID := "tx_paypal_123"
	webhookID := "WH-99887766"
	msg := fmt.Sprintf("%s|%s|%s|%d", txID, tsRFC, webhookID, crc32.ChecksumIEEE(body))
	digest := sha256.Sum256([]byte(msg))
	sig, err := rsa.SignPKCS1v15(rand.Reader, priv, crypto.SHA256, digest[:])
	if err != nil {
		t.Fatalf("rsa sign failed: %v", err)
	}
	h := http.Header{}
	h.Set("PAYPAL-TRANSMISSION-ID", txID)
	h.Set("PAYPAL-TRANSMISSION-TIME", tsRFC)
	h.Set("PAYPAL-AUTH-ALGO", "SHA256withRSA")
	h.Set("PAYPAL-TRANSMISSION-SIG", base64.StdEncoding.EncodeToString(sig))
	paypalSecret := webhookID + "\n" + string(pubPEM)
	if err := verifyFixture(t, reg, "paypal", paypalSecret, h, body, now); err != nil {
		t.Fatalf("paypal valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "paypal", paypalSecret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("paypal skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Square (base64 HMAC-SHA256 over notificationURL + raw body)
	notifURL := "https://ingest.hookstride.example/hooks/square"
	h = http.Header{}
	h.Set(NotificationURLHeader, notifURL)
	h.Set("X-Square-HmacSha256-Signature", hmacB64([]byte(secret), append([]byte(notifURL), body...)))
	if err := verifyFixture(t, reg, "square", secret, h, body, now); err != nil {
		t.Fatalf("square valid failed: %v", err)
	}

	// Zendesk (base64 HMAC-SHA256 over RFC3339 timestamp + raw body, no separator)
	h = http.Header{}
	h.Set("X-Zendesk-Webhook-Signature-Timestamp", tsRFC)
	h.Set("X-Zendesk-Webhook-Signature", hmacB64([]byte(secret), append([]byte(tsRFC), body...)))
	if err := verifyFixture(t, reg, "zendesk", secret, h, body, now); err != nil {
		t.Fatalf("zendesk valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "zendesk", secret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("zendesk skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Shared-secret headers: Auth0 & Cloudflare
	for _, tc := range [][2]string{
		{"auth0", "Authorization"},
		{"cloudflare", "cf-webhook-auth"},
	} {
		h = http.Header{}
		h.Set(tc[1], secret)
		if err := verifyFixture(t, reg, tc[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", tc[0], err)
		}
	}

	// Jira (sha256=<hex>)
	h = http.Header{}
	h.Set("X-Hub-Signature", "sha256="+hmacHex(HashSHA256, secret, body))
	if err := verifyFixture(t, reg, "jira", secret, h, body, now); err != nil {
		t.Fatalf("jira valid failed: %v", err)
	}

	// LaunchDarkly, Gitea, Dropbox (raw hex HMAC-SHA256)
	for _, tc := range [][2]string{
		{"launchdarkly", "X-LD-Signature"},
		{"gitea", "X-Gitea-Signature"},
		{"dropbox", "X-Dropbox-Signature"},
	} {
		h = http.Header{}
		h.Set(tc[1], hmacHex(HashSHA256, secret, body))
		if err := verifyFixture(t, reg, tc[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", tc[0], err)
		}
	}

	// Buildkite (timestamp=<unix>,signature=<hex>)
	h = http.Header{}
	bkSig := hmacHex(HashSHA256, secret, append([]byte(ts+"."), body...))
	h.Set("X-Buildkite-Signature", fmt.Sprintf("timestamp=%s,signature=%s", ts, bkSig))
	if err := verifyFixture(t, reg, "buildkite", secret, h, body, now); err != nil {
		t.Fatalf("buildkite valid failed: %v", err)
	}
}

func hmacSHA1B64(key, payload []byte) string {
	m := hmac.New(sha1.New, key)
	_, _ = m.Write(payload)
	return base64.StdEncoding.EncodeToString(m.Sum(nil))
}

func TestCatalogAIAndSupport(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0)
	ts := strconv.FormatInt(now.Unix(), 10)
	tsMs := strconv.FormatInt(now.UnixMilli(), 10)
	body := []byte(`{"id":"evt_6","type":"response.completed"}`)
	secret := "wave6_test_secret"

	// OpenAI (Standard Webhooks)
	rawKey := []byte("0123456789abcdef0123456789abcdef")
	whsec := "whsec_" + base64.StdEncoding.EncodeToString(rawKey)
	msgID := "msg_openai_w6"
	swSig := hmacB64(rawKey, append([]byte(msgID+"."+ts+"."), body...))
	h := http.Header{}
	h.Set("Webhook-Id", msgID)
	h.Set("Webhook-Timestamp", ts)
	h.Set("Webhook-Signature", "v1,"+swSig)
	if err := verifyFixture(t, reg, "openai", whsec, h, body, now); err != nil {
		t.Fatalf("openai valid failed: %v", err)
	}

	// ElevenLabs (t=<unix>,v0=<hex>)
	h = http.Header{}
	elSig := hmacHex(HashSHA256, secret, append([]byte(ts+"."), body...))
	h.Set("ElevenLabs-Signature", fmt.Sprintf("t=%s,v0=%s", ts, elSig))
	if err := verifyFixture(t, reg, "elevenlabs", secret, h, body, now); err != nil {
		t.Fatalf("elevenlabs valid failed: %v", err)
	}

	// Tailscale (t=<unix>,v1=<hex>)
	h = http.Header{}
	tsSig := hmacHex(HashSHA256, secret, append([]byte(ts+"."), body...))
	h.Set("Tailscale-Webhook-Signature", fmt.Sprintf("t=%s,v1=%s", ts, tsSig))
	if err := verifyFixture(t, reg, "tailscale", secret, h, body, now); err != nil {
		t.Fatalf("tailscale valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "tailscale", secret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("tailscale skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Attio & Plain (raw hex HMAC-SHA256)
	for _, tc := range [][2]string{
		{"attio", "Attio-Signature"},
		{"plain", "Plain-Request-Signature"},
	} {
		h = http.Header{}
		h.Set(tc[1], hmacHex(HashSHA256, secret, body))
		if err := verifyFixture(t, reg, tc[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", tc[0], err)
		}
	}

	// Front (base64 HMAC-SHA256 over {ts_ms}:{raw_body})
	h = http.Header{}
	h.Set("X-Front-Request-Timestamp", tsMs)
	h.Set("X-Front-Signature", hmacB64([]byte(secret), append([]byte(tsMs+":"), body...)))
	if err := verifyFixture(t, reg, "front", secret, h, body, now); err != nil {
		t.Fatalf("front valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "front", secret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("front skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Help Scout (base64 HMAC-SHA1 over raw body)
	h = http.Header{}
	h.Set("X-HelpScout-Signature", hmacSHA1B64([]byte(secret), body))
	if err := verifyFixture(t, reg, "helpscout", secret, h, body, now); err != nil {
		t.Fatalf("helpscout valid failed: %v", err)
	}

	// Chargebee (Authorization shared secret / Basic auth header)
	h = http.Header{}
	h.Set("Authorization", "Basic dXNlcjpwYXNz")
	if err := verifyFixture(t, reg, "chargebee", "Basic dXNlcjpwYXNz", h, body, now); err != nil {
		t.Fatalf("chargebee valid failed: %v", err)
	}
}

func TestCatalogMessagingAndPay(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0).UTC()
	ts := strconv.FormatInt(now.Unix(), 10)
	tsMs := strconv.FormatInt(now.UnixMilli(), 10)
	body := []byte(`{"id":"evt_7","type":"message.delivered"}`)
	secret := "wave7_test_secret"

	// WhatsApp, Meta Graph, Mollie (sha256=<hex> over raw body)
	sha256Hex := "sha256=" + hmacHex(HashSHA256, secret, body)
	for _, tc := range [][2]string{
		{"whatsapp", "X-Hub-Signature-256"},
		{"meta_graph", "X-Hub-Signature-256"},
		{"mollie", "X-Mollie-Signature"},
	} {
		h := http.Header{}
		h.Set(tc[1], sha256Hex)
		if err := verifyFixture(t, reg, tc[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", tc[0], err)
		}
	}

	// Heroku (base64 HMAC-SHA256 over raw body)
	h := http.Header{}
	h.Set("Heroku-Webhook-Hmac-SHA256", hmacB64([]byte(secret), body))
	if err := verifyFixture(t, reg, "heroku", secret, h, body, now); err != nil {
		t.Fatalf("heroku valid failed: %v", err)
	}

	// Mailchimp (t=<unix>,v1=<hex>)
	h = http.Header{}
	mcSig := hmacHex(HashSHA256, secret, append([]byte(ts+"."), body...))
	h.Set("X-Mailchimp-Signature", fmt.Sprintf("t=%s,v1=%s", ts, mcSig))
	if err := verifyFixture(t, reg, "mailchimp", secret, h, body, now); err != nil {
		t.Fatalf("mailchimp valid failed: %v", err)
	}

	// Klaviyo (hex HMAC-SHA256 over raw_body + Klaviyo-Timestamp)
	h = http.Header{}
	h.Set("Klaviyo-Timestamp", ts)
	h.Set("Klaviyo-Signature", hmacHex(HashSHA256, secret, append(append([]byte{}, body...), ts...)))
	if err := verifyFixture(t, reg, "klaviyo", secret, h, body, now); err != nil {
		t.Fatalf("klaviyo valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "klaviyo", secret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("klaviyo skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Twilio SendGrid (ECDSA P-256 ASN.1 DER base64 over SHA256(ts + body))
	priv, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("ecdsa keygen failed: %v", err)
	}
	pubDER, err := x509.MarshalPKIXPublicKey(&priv.PublicKey)
	if err != nil {
		t.Fatalf("ecdsa marshal failed: %v", err)
	}
	pubPEM := pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: pubDER})
	sum := sha256.Sum256(append([]byte(ts), body...))
	ecSig, err := ecdsa.SignASN1(rand.Reader, priv, sum[:])
	if err != nil {
		t.Fatalf("ecdsa sign failed: %v", err)
	}
	h = http.Header{}
	h.Set("X-Twilio-Email-Event-Webhook-Timestamp", ts)
	h.Set("X-Twilio-Email-Event-Webhook-Signature", base64.StdEncoding.EncodeToString(ecSig))
	if err := verifyFixture(t, reg, "sendgrid", string(pubPEM), h, body, now); err != nil {
		t.Fatalf("sendgrid valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "sendgrid", base64.StdEncoding.EncodeToString(pubDER), h, body, now); err != nil {
		t.Fatalf("sendgrid base64 pubkey valid failed: %v", err)
	}

	// Mercado Pago (manifest HMAC-SHA256 hex)
	reqID := "req-mp-9988"
	dataID := "123456789"
	manifest := fmt.Sprintf("id:%s;request-id:%s;ts:%s;", dataID, reqID, tsMs)
	mpSig := hmacHex(HashSHA256, secret, []byte(manifest))
	h = http.Header{}
	h.Set(DataIDHeader, dataID)
	h.Set("X-Request-Id", reqID)
	h.Set("x-signature", fmt.Sprintf("ts=%s,v1=%s", tsMs, mpSig))
	if err := verifyFixture(t, reg, "mercadopago", secret, h, body, now); err != nil {
		t.Fatalf("mercadopago valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "mercadopago", secret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("mercadopago skew expected ErrTimestampOutOfSkew, got %v", err)
	}
}

func TestCatalogEmailAndCRM(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0).UTC()
	ts := strconv.FormatInt(now.Unix(), 10)
	tsMs := strconv.FormatInt(now.UnixMilli(), 10)
	secret := "wave8_test_secret"

	// Mailgun (JSON signature.{timestamp,token,signature})
	token := "e0b5477167110d68991efc6b9f89f0a11066af27834600e123"
	mgSig := hmacHex(HashSHA256, secret, []byte(ts+token))
	mgBody := []byte(fmt.Sprintf(`{"signature":{"timestamp":"%s","token":"%s","signature":"%s"},"event-data":{"event":"delivered"}}`, ts, token, mgSig))
	if err := verifyFixture(t, reg, "mailgun", secret, http.Header{}, mgBody, now); err != nil {
		t.Fatalf("mailgun valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "mailgun", secret, http.Header{}, mgBody, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("mailgun skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// HubSpot v3 (base64 HMAC-SHA256 over method + uri + body + ts_ms)
	hsURI := "https://ingest.hookstride.example/hooks/hubspot"
	hsBody := []byte(`[{"subscriptionType":"contact.creation"}]`)
	h := http.Header{}
	h.Set(NotificationURLHeader, hsURI)
	h.Set(HTTPMethodHeader, http.MethodPost)
	h.Set("X-HubSpot-Request-Timestamp", tsMs)
	h.Set("X-HubSpot-Signature-v3", hmacB64([]byte(secret), []byte("POST"+hsURI+string(hsBody)+tsMs)))
	if err := verifyFixture(t, reg, "hubspot", secret, h, hsBody, now); err != nil {
		t.Fatalf("hubspot valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "hubspot", secret, h, hsBody, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("hubspot skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// Twilio (base64 HMAC-SHA1 over url + sorted form params)
	twURL := "https://ingest.hookstride.example/hooks/twilio"
	twBody := []byte("To=%2B18005551212&CallSid=CA123&From=%2B12349013030")
	twSigned := twURL + "CallSidCA123" + "From+12349013030" + "To+18005551212"
	h = http.Header{}
	h.Set(NotificationURLHeader, twURL)
	h.Set("Content-Type", "application/x-www-form-urlencoded")
	h.Set("X-Twilio-Signature", hmacSHA1B64([]byte(secret), []byte(twSigned)))
	if err := verifyFixture(t, reg, "twilio", secret, h, twBody, now); err != nil {
		t.Fatalf("twilio valid failed: %v", err)
	}

	// Adyen (hmacsignature header, hex-decoded HMAC key)
	adyenHexKey := "6D5BADA576A73109D879220DCB793FFD67DEF7AA18C74CCC0AB66FD87AC8AEEA"
	adyenKeyBytes, _ := hex.DecodeString(adyenHexKey)
	adyenBody := []byte(`{"type":"balancePlatform.accountHolder.created"}`)
	mac := hmac.New(sha256.New, adyenKeyBytes)
	_, _ = mac.Write(adyenBody)
	h = http.Header{}
	h.Set("hmacsignature", base64.StdEncoding.EncodeToString(mac.Sum(nil)))
	if err := verifyFixture(t, reg, "adyen", adyenHexKey, h, adyenBody, now); err != nil {
		t.Fatalf("adyen valid failed: %v", err)
	}

	// Grafana Alerting (raw hex HMAC-SHA256)
	gfBody := []byte(`{"status":"firing"}`)
	h = http.Header{}
	h.Set("X-Grafana-Alerting-Signature", hmacHex(HashSHA256, secret, gfBody))
	if err := verifyFixture(t, reg, "grafana", secret, h, gfBody, now); err != nil {
		t.Fatalf("grafana valid failed: %v", err)
	}

	// Postmark & Okta (Authorization shared secret / Basic auth)
	for _, slug := range []string{"postmark", "okta"} {
		h = http.Header{}
		h.Set("Authorization", "Basic dXNlcjpwYXNz")
		if err := verifyFixture(t, reg, slug, "Basic dXNlcjpwYXNz", h, gfBody, now); err != nil {
			t.Fatalf("%s valid failed: %v", slug, err)
		}
	}
}

func TestCatalogFinalMainstream(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0).UTC()
	ts := strconv.FormatInt(now.Unix(), 10)
	body := []byte(`{"id":"evt_9","type":"deploy.succeeded"}`)
	secret := "wave9_test_secret"

	// BigCommerce & Supabase (Standard Webhooks)
	rawKey := []byte("0123456789abcdef0123456789abcdef")
	whsec := "whsec_" + base64.StdEncoding.EncodeToString(rawKey)
	msgID := "msg_wave9_sw"
	swSig := hmacB64(rawKey, append([]byte(msgID+"."+ts+"."), body...))
	for _, slug := range []string{"bigcommerce", "supabase"} {
		h := http.Header{}
		h.Set("Webhook-Id", msgID)
		h.Set("Webhook-Timestamp", ts)
		h.Set("Webhook-Signature", "v1,"+swSig)
		if err := verifyFixture(t, reg, slug, whsec, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", slug, err)
		}
	}

	// Netlify (HS256 JWS with iss=netlify and sha256(body))
	hdrB64 := base64.RawURLEncoding.EncodeToString([]byte(`{"alg":"HS256","typ":"JWT"}`))
	sum := sha256.Sum256(body)
	claims := fmt.Sprintf(`{"iss":"netlify","sha256":"%s"}`, hex.EncodeToString(sum[:]))
	payB64 := base64.RawURLEncoding.EncodeToString([]byte(claims))
	signingInput := hdrB64 + "." + payB64
	mac := hmac.New(sha256.New, []byte(secret))
	_, _ = mac.Write([]byte(signingInput))
	jws := signingInput + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	h := http.Header{}
	h.Set("X-Webhook-Signature", jws)
	if err := verifyFixture(t, reg, "netlify", secret, h, body, now); err != nil {
		t.Fatalf("netlify valid failed: %v", err)
	}

	// Trello (base64 HMAC-SHA1 over rawBody + callbackURL)
	cbURL := "https://ingest.hookstride.example/hooks/trello"
	h = http.Header{}
	h.Set(NotificationURLHeader, cbURL)
	h.Set("X-Trello-Webhook", hmacSHA1B64([]byte(secret), append(append([]byte{}, body...), cbURL...)))
	if err := verifyFixture(t, reg, "trello", secret, h, body, now); err != nil {
		t.Fatalf("trello valid failed: %v", err)
	}

	// MongoDB Atlas (base64 HMAC-SHA1 over raw body)
	h = http.Header{}
	h.Set("X-MMS-Signature", hmacSHA1B64([]byte(secret), body))
	if err := verifyFixture(t, reg, "mongodb_atlas", secret, h, body, now); err != nil {
		t.Fatalf("mongodb_atlas valid failed: %v", err)
	}

	// Figma (JSON body passcode)
	fgBody := []byte(fmt.Sprintf(`{"event_type":"FILE_UPDATE","passcode":"%s"}`, secret))
	if err := verifyFixture(t, reg, "figma", secret, http.Header{}, fgBody, now); err != nil {
		t.Fatalf("figma valid failed: %v", err)
	}

	// Braintree is discoverable but must not accept callback traffic.
	btBody := []byte("bt_signature=fixture%7C00&bt_payload=fixture")
	if err := verifyFixture(t, reg, "braintree", secret, http.Header{}, btBody, now); !errors.Is(err, ErrUnsupportedScheme) {
		t.Fatalf("Braintree must stay unavailable: %v", err)
	}
	if spec, ok := reg.Get("braintree"); !ok || spec.Verified {
		t.Fatal("Braintree catalog must not advertise verified intake")
	}

	// Shared-secret header providers
	for _, tc := range [][2]string{
		{"digitalocean", "Authorization"},
		{"datadog", "X-Webhook-Secret"},
		{"contentful", "X-Contentful-Webhook-Secret"},
		{"salesforce", "Authorization"},
		{"freshdesk", "X-Freshdesk-Webhook-Secret"},
	} {
		h = http.Header{}
		h.Set(tc[1], secret)
		if err := verifyFixture(t, reg, tc[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", tc[0], err)
		}
	}
}

func TestCatalogGlobalAndAfrica(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766150000, 0)
	tsStr := strconv.FormatInt(now.Unix(), 10)
	body := []byte(`{"id":"evt_1","type":"test.event"}`)

	t.Run("checkout", func(t *testing.T) {
		secret := "cko_secret"
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write(body)
		h := http.Header{}
		h.Set("Cko-Signature", hex.EncodeToString(mac.Sum(nil)))
		if err := verifyFixture(t, reg, "checkout", secret, h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
		if err := verifyFixture(t, reg, "checkout", "wrong", h, body, now); err == nil {
			t.Fatal("expected rejection for wrong secret")
		}
	})

	t.Run("gocardless", func(t *testing.T) {
		secret := "gc_secret"
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write(body)
		h := http.Header{}
		h.Set("Webhook-Signature", hex.EncodeToString(mac.Sum(nil)))
		if err := verifyFixture(t, reg, "gocardless", secret, h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("monnify", func(t *testing.T) {
		secret := "mnf_secret"
		mac := hmac.New(sha512.New, []byte(secret))
		mac.Write(body)
		h := http.Header{}
		h.Set("monnify-signature", hex.EncodeToString(mac.Sum(nil)))
		if err := verifyFixture(t, reg, "monnify", secret, h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("recurly", func(t *testing.T) {
		secret := "rec_secret"
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write([]byte(tsStr + "."))
		mac.Write(body)
		h := http.Header{}
		h.Set("recurly-signature", tsStr+",deadbeef,"+hex.EncodeToString(mac.Sum(nil)))
		if err := verifyFixture(t, reg, "recurly", secret, h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("telnyx", func(t *testing.T) {
		pub, priv, err := ed25519.GenerateKey(rand.Reader)
		if err != nil {
			t.Fatalf("keygen: %v", err)
		}
		msg := append([]byte(tsStr+"|"), body...)
		sig := ed25519.Sign(priv, msg)
		h := http.Header{}
		h.Set("telnyx-signature-ed25519", base64.StdEncoding.EncodeToString(sig))
		h.Set("telnyx-timestamp", tsStr)
		if err := verifyFixture(t, reg, "telnyx", base64.StdEncoding.EncodeToString(pub), h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("persona", func(t *testing.T) {
		secret := "persona_secret"
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write([]byte(tsStr + "."))
		mac.Write(body)
		sig := hex.EncodeToString(mac.Sum(nil))
		h := http.Header{}
		h.Set("Persona-Signature", "t="+tsStr+",v1=bad000 t="+tsStr+",v1="+sig)
		if err := verifyFixture(t, reg, "persona", secret, h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("sumsub", func(t *testing.T) {
		secret := "sumsub_secret"
		mac := hmac.New(sha512.New, []byte(secret))
		mac.Write(body)
		h := http.Header{}
		h.Set("X-Payload-Digest", hex.EncodeToString(mac.Sum(nil)))
		h.Set("X-Payload-Digest-Alg", "HMAC_SHA512_HEX")
		if err := verifyFixture(t, reg, "sumsub", secret, h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("cloudinary", func(t *testing.T) {
		secret := "cld_secret"
		s := sha256.New()
		s.Write(body)
		s.Write([]byte(tsStr))
		s.Write([]byte(secret))
		h := http.Header{}
		h.Set("X-Cld-Signature", hex.EncodeToString(s.Sum(nil)))
		h.Set("X-Cld-Timestamp", tsStr)
		if err := verifyFixture(t, reg, "cloudinary", secret, h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("monday", func(t *testing.T) {
		secret := "monday_secret"
		hdr := base64.RawURLEncoding.EncodeToString([]byte(`{"alg":"HS256","typ":"JWT"}`))
		pay := base64.RawURLEncoding.EncodeToString([]byte(`{"exp":` + strconv.FormatInt(now.Unix()+60, 10) + `}`))
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write([]byte(hdr + "." + pay))
		sig := base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
		h := http.Header{}
		h.Set("Authorization", hdr+"."+pay+"."+sig)
		if err := verifyFixture(t, reg, "monday", secret, h, body, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("dropbox_sign", func(t *testing.T) {
		secret := "hs_api_key"
		et, ev := "1766150000", "signature_request_all_signed"
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write([]byte(et + ev))
		payload := []byte(`{"event":{"event_time":"` + et + `","event_type":"` + ev + `","event_hash":"` + hex.EncodeToString(mac.Sum(nil)) + `"}}`)
		if err := verifyFixture(t, reg, "dropbox_sign", secret, http.Header{}, payload, now); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})
}

// Both use a provider-specific raw body HMAC-SHA256. Keep the verifier
// independently covered even while managed vendor setup is not qualified.
func TestLinearAndRazorpayRawBodySignatures(t *testing.T) {
	reg := DefaultRegistry()
	for _, tc := range []struct{ provider, header, body string }{
		{"linear", "Linear-Signature", `{"type":"Issue","action":"create"}`},
		{"razorpay", "X-Razorpay-Signature", `{"event":"payment.captured","payload":{"payment":{"entity":{"id":"fixture"}}}}`},
	} {
		t.Run(tc.provider, func(t *testing.T) {
			const secret = "synthetic-wire-fixture-signing-key"
			headers := http.Header{}
			headers.Set(tc.header, hmacHex(HashSHA256, secret, []byte(tc.body)))
			if err := verifyFixture(t, reg, tc.provider, secret, headers, []byte(tc.body), time.Now()); err != nil {
				t.Fatal(err)
			}
			if err := verifyFixture(t, reg, tc.provider, secret, headers, []byte(tc.body+" "), time.Now()); !errors.Is(err, ErrInvalidSignature) {
				t.Fatalf("tampering: %v", err)
			}
			headers.Del(tc.header)
			if err := verifyFixture(t, reg, tc.provider, secret, headers, []byte(tc.body), time.Now()); !errors.Is(err, ErrMissingSignature) {
				t.Fatalf("no signature: %v", err)
			}
		})
	}
}
