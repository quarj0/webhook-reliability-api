package sources

import (
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"testing"
	"time"
)

func hmacHex(alg HashAlg, secret string, data []byte) string {
	if alg == HashSHA512 {
		m := hmac.New(sha512.New, []byte(secret))
		m.Write(data)
		return hex.EncodeToString(m.Sum(nil))
	}
	m := hmac.New(sha256.New, []byte(secret))
	m.Write(data)
	return hex.EncodeToString(m.Sum(nil))
}

func hmacB64(key, data []byte) string {
	m := hmac.New(sha256.New, key)
	m.Write(data)
	return base64.StdEncoding.EncodeToString(m.Sum(nil))
}

func TestRegistryFailsClosed(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0)
	if err := verifyFixture(t, reg, "nonexistent", "sec", http.Header{}, []byte("{}"), now); !errors.Is(err, ErrUnknownProvider) {
		t.Fatalf("expected ErrUnknownProvider, got %v", err)
	}
	if err := verifyFixture(t, reg, "github", "", http.Header{}, []byte("{}"), now); !errors.Is(err, ErrMissingSecret) {
		t.Fatalf("expected ErrMissingSecret, got %v", err)
	}
}

func TestWave1ProvidersVerify(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0)
	ts := strconv.FormatInt(now.Unix(), 10)
	body := []byte(`{"id":"evt_1","type":"invoice.paid"}`)
	secret := "test_secret_value"

	// 1. Custom
	h := http.Header{}
	h.Set("X-Webhook-Timestamp", ts)
	h.Set("X-Webhook-Signature", "sha256="+hmacHex(HashSHA256, secret, append([]byte(ts+"."), body...)))
	if err := verifyFixture(t, reg, "custom", secret, h, body, now); err != nil {
		t.Fatalf("custom valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "custom", secret, h, body, now.Add(301*time.Second)); !errors.Is(err, ErrTimestampOutOfSkew) {
		t.Fatalf("custom skew expected ErrTimestampOutOfSkew, got %v", err)
	}

	// 2. GitHub
	h = http.Header{}
	h.Set("X-Hub-Signature-256", "sha256="+hmacHex(HashSHA256, secret, body))
	if err := verifyFixture(t, reg, "github", secret, h, body, now); err != nil {
		t.Fatalf("github valid failed: %v", err)
	}
	if err := verifyFixture(t, reg, "github", secret, h, []byte(`{"tampered":true}`), now); !errors.Is(err, ErrInvalidSignature) {
		t.Fatalf("github tampered expected ErrInvalidSignature, got %v", err)
	}

	// 3. Paystack (SHA-512)
	h = http.Header{}
	h.Set("X-Paystack-Signature", hmacHex(HashSHA512, secret, body))
	if err := verifyFixture(t, reg, "paystack", secret, h, body, now); err != nil {
		t.Fatalf("paystack valid failed: %v", err)
	}

	// 4. Stripe (KV rotation)
	h = http.Header{}
	sig := hmacHex(HashSHA256, secret, append([]byte(ts+"."), body...))
	h.Set("Stripe-Signature", fmt.Sprintf("t=%s,v1=deadbeef,v1=%s", ts, sig))
	if err := verifyFixture(t, reg, "stripe", secret, h, body, now); err != nil {
		t.Fatalf("stripe rotation valid failed: %v", err)
	}

	// 5. Shopify (base64 HMAC-SHA256)
	h = http.Header{}
	h.Set("X-Shopify-Hmac-Sha256", hmacB64([]byte(secret), body))
	if err := verifyFixture(t, reg, "shopify", secret, h, body, now); err != nil {
		t.Fatalf("shopify valid failed: %v", err)
	}

	// 6. Paddle (semicolon KV + colon separator)
	h = http.Header{}
	psig := hmacHex(HashSHA256, secret, append([]byte(ts+":"), body...))
	h.Set("Paddle-Signature", fmt.Sprintf("ts=%s;h1=%s", ts, psig))
	if err := verifyFixture(t, reg, "paddle", secret, h, body, now); err != nil {
		t.Fatalf("paddle valid failed: %v", err)
	}

	// 7. Slack (v0:{ts}:{body})
	h = http.Header{}
	h.Set("X-Slack-Request-Timestamp", ts)
	h.Set("X-Slack-Signature", "v0="+hmacHex(HashSHA256, secret, append([]byte("v0:"+ts+":"), body...)))
	if err := verifyFixture(t, reg, "slack", secret, h, body, now); err != nil {
		t.Fatalf("slack valid failed: %v", err)
	}

	// 8. Standard Webhooks (whsec_ base64 key + space-delimited v1,<b64>)
	rawKey := []byte("0123456789abcdef0123456789abcdef")
	whsec := "whsec_" + base64.StdEncoding.EncodeToString(rawKey)
	msgID := "msg_2KWPBgLlAfxbP2"
	swSig := hmacB64(rawKey, append([]byte(msgID+"."+ts+"."), body...))
	h = http.Header{}
	h.Set("Webhook-Id", msgID)
	h.Set("Webhook-Timestamp", ts)
	h.Set("Webhook-Signature", "v1,invalid v1,"+swSig)
	if err := verifyFixture(t, reg, "standard_webhooks", whsec, h, body, now); err != nil {
		t.Fatalf("standard_webhooks valid failed: %v", err)
	}

	// 9. Shared secret header (GitLab, Telegram, Flutterwave)
	for _, slugHeader := range [][2]string{
		{"gitlab", "X-Gitlab-Token"},
		{"telegram", "X-Telegram-Bot-Api-Secret-Token"},
		{"flutterwave", "Verif-Hash"},
	} {
		h = http.Header{}
		h.Set(slugHeader[1], secret)
		if err := verifyFixture(t, reg, slugHeader[0], secret, h, body, now); err != nil {
			t.Fatalf("%s valid failed: %v", slugHeader[0], err)
		}
	}

	// 10. Discord (Ed25519)
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatalf("ed25519 keygen failed: %v", err)
	}
	dsMsg := append([]byte(ts), body...)
	dsSig := ed25519.Sign(priv, dsMsg)
	h = http.Header{}
	h.Set("X-Signature-Timestamp", ts)
	h.Set("X-Signature-Ed25519", hex.EncodeToString(dsSig))
	if err := verifyFixture(t, reg, "discord", hex.EncodeToString(pub), h, body, now); err != nil {
		t.Fatalf("discord ed25519 valid failed: %v", err)
	}
}

func TestGenericStandardWebhooksStrictHeaders(t *testing.T) {
	reg := DefaultRegistry()
	now := time.Unix(1766100000, 0)
	ts := strconv.FormatInt(now.Unix(), 10)
	body := []byte(`{ "type":"event.test" }`)
	key := []byte("0123456789abcdef0123456789abcdef")
	secret := "whsec_" + base64.StdEncoding.EncodeToString(key)
	verify := func(id, stamp, credential string, alter func(http.Header), want bool) {
		t.Helper()
		h := http.Header{}
		h.Set("Webhook-Id", id)
		h.Set("Webhook-Timestamp", stamp)
		h.Set("Webhook-Signature", "v1,invalid v1,"+hmacB64(key, append([]byte(id+"."+stamp+"."), body...)))
		if alter != nil {
			alter(h)
		}
		err := verifyFixture(t, reg, "standard_webhooks", credential, h, body, now)
		if (err == nil) != want {
			t.Fatalf("verification success=%v want=%v: %v", err == nil, want, err)
		}
	}
	verify("msg_123", ts, secret, nil, true)
	verify("msg.123", ts, secret, nil, false)
	verify("msg 123", ts, secret, nil, false)
	verify("msg_123", ts, secret[6:], nil, false)
	verify("msg_123", strconv.FormatInt(now.Unix()-301, 10), secret, nil, false)
	for _, field := range []string{"Webhook-Id", "Webhook-Timestamp", "Webhook-Signature"} {
		verify("msg_123", ts, secret, func(h http.Header) { h.Add(field, h.Get(field)) }, false)
	}
}
