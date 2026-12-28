package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

const bearerFixtureSource = "47c64252-d311-4a8b-a90f-fe6e3c01d4e4"
const bearerFixtureHost = "api-qa.example.com"
const bearerFixtureProfile = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
const bearerFixtureNonce = "f58f65db-87c7-48fb-8c3a-e173dd1cbe79"
const bearerFixtureToken = "synthetic-telegram-token_123"

func signBearerFixture(r *http.Request, raw, key []byte, stamp int64, source, provider string) {
	signBearerFixtureNonce(r, raw, key, stamp, source, provider, bearerFixtureNonce, bearerFixtureProfile)
}

func signBearerFixtureNonce(r *http.Request, raw, key []byte, stamp int64, source, provider, nonce, profile string) {
	// Synthetic HTTPS edge only. The production edge key/route is not
	// provisioned by this fixture. Client-supplied proof is always replaced.
	r.Header.Del(bearerEdgeProofHeader)
	r.Header.Del(bearerEdgeSignatureHeader)
	digest := sha256.Sum256(raw)
	credentialTag, _ := bearerCredentialBinding(provider, r.Header, key)
	proof := strings.Join([]string{
		"hookstride-bearer-edge-v2", bearerFixtureHost, http.MethodPost, r.URL.EscapedPath(),
		source, strconv.FormatInt(stamp, 10), nonce, hex.EncodeToString(digest[:]),
		provider, credentialTag, profile,
	}, "\n")
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(proof))
	r.Header.Set(bearerEdgeProofHeader, base64.RawURLEncoding.EncodeToString([]byte(proof)))
	r.Header.Set(bearerEdgeSignatureHeader, base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
}

func TestVersionedBearerEdgeExactProviderIdentity(t *testing.T) {
	now := time.Unix(1798488000, 0)
	key := bytes.Repeat([]byte{17}, sha256.Size)
	path := "/ingest/v2/" + bearerFixtureSource + "/"
	basic := "Basic " + base64.StdEncoding.EncodeToString([]byte("synthetic:chargebee-secret"))
	telegramBody := []byte(`{"update_id":6423,"message":{"text":"` + strings.Repeat("x", 65500) + `"}}`)
	chargebeeBody := []byte(`{"id":"ev_fixture","event_type":"subscription_created","content":{"x":1}}`)
	if len(telegramBody) <= 65536 {
		t.Fatal("expected two-unit raw envelope")
	}
	for _, tc := range []struct {
		provider, credential, header, keyID, eventType string
		body                                          []byte
	}{
		{"telegram", bearerFixtureToken, "X-Telegram-Bot-Api-Secret-Token", "6423", "telegram.update", telegramBody},
		{"chargebee", basic, "Authorization", "ev_fixture", "subscription_created", chargebeeBody},
	} {
		t.Run(tc.provider, func(t *testing.T) {
			origin := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				raw, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxPayload))
				if err != nil {
					http.Error(w, "invalid", 400)
					return
				}
				got, err := verifyBearerProviderNotification(r, bearerFixtureSource, tc.provider,
					tc.credential, bearerFixtureHost, bearerFixtureProfile, key, raw, now)
				if err != nil {
					http.Error(w, "rejected", 401)
					return
				}
				if got.key != tc.keyID || got.eventType != tc.eventType ||
					got.fingerprint != sha256.Sum256(tc.body) || got.rawBytes != len(tc.body) ||
					got.edgeNonce != bearerFixtureNonce || got.edgeProofDigest == ([32]byte{}) ||
					!got.edgeIssuedAt.Equal(now) || got.edgeProfile != bearerFixtureProfile {
					http.Error(w, "identity differs", 422)
					return
				}
				_, _ = fmt.Fprint(w, (got.rawBytes+65535)/65536)
			}))
			defer origin.Close()
			edge := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.TLS == nil || !r.TLS.HandshakeComplete || r.Host != bearerFixtureHost ||
					r.Method != http.MethodPost || r.URL.EscapedPath() != path || r.URL.RawQuery != "" {
					http.Error(w, "edge rejected", 401)
					return
				}
				body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxPayload))
				if err != nil {
					http.Error(w, "invalid", 400)
					return
				}
				out, err := http.NewRequestWithContext(r.Context(), http.MethodPost, origin.URL+path, bytes.NewReader(body))
				if err != nil {
					http.Error(w, "invalid", 400)
					return
				}
				out.Host = bearerFixtureHost
				out.Header = r.Header.Clone()
				signBearerFixture(out, body, key, now.Unix(), bearerFixtureSource, tc.provider)
				res, err := origin.Client().Do(out)
				if err != nil {
					http.Error(w, "origin unavailable", 503)
					return
				}
				defer res.Body.Close()
				w.WriteHeader(res.StatusCode)
				_, _ = io.Copy(w, res.Body)
			}))
			defer edge.Close()

			send := func(client *http.Client, url, credential string, spoof bool) (int, string) {
				t.Helper()
				req, err := http.NewRequest(http.MethodPost, url+path, bytes.NewReader(tc.body))
				if err != nil {
					t.Fatal("invalid fixture request")
				}
				req.Host = bearerFixtureHost
				req.Header.Set("Content-Type", "application/json")
				req.Header.Set(tc.header, credential)
				if spoof {
					req.Header.Set("X-Forwarded-Proto", "https")
					req.Header.Set(bearerEdgeProofHeader, "attacker-proof")
					req.Header.Set(bearerEdgeSignatureHeader, "attacker-signature")
				}
				res, err := client.Do(req)
				if err != nil {
					t.Fatal("fixture request failed")
				}
				defer res.Body.Close()
				body, err := io.ReadAll(res.Body)
				if err != nil {
					t.Fatal("invalid response")
				}
				return res.StatusCode, string(body)
			}
			if status, units := send(edge.Client(), edge.URL, tc.credential, true); status != 200 ||
				units != strconv.Itoa((len(tc.body)+65535)/65536) {
				t.Fatal("exact signed synthetic edge body failed")
			}
			if status, _ := send(origin.Client(), origin.URL, tc.credential, true); status != 401 {
				t.Fatal("direct HTTP/forwarded-protocol spoof passed")
			}
			if status, _ := send(edge.Client(), edge.URL, "wrong-provider-credential", false); status != 401 {
				t.Fatal("edge signature bypassed provider credential")
			}
		})
	}
}

func TestVersionedBearerEdgeTamperAndJSONBounds(t *testing.T) {
	now := time.Unix(1798488000, 0)
	key := bytes.Repeat([]byte{21}, sha256.Size)
	raw := []byte(`{"update_id":9,"message":{"text":"ok"}}`)
	path := "/ingest/v2/" + bearerFixtureSource + "/"
	for _, tc := range []struct {
		name   string
		change func(*http.Request, []byte) []byte
	}{
		{"modified body", func(_ *http.Request, _ []byte) []byte {
			return []byte(`{"update_id":9,"message":{"text":"padding"}}`)
		}},
		{"untrusted host", func(r *http.Request, b []byte) []byte { r.Host = "foreign.example.com"; return b }},
		{"foreign path", func(r *http.Request, b []byte) []byte { r.URL.Path = "/ingest/v2/other/"; return b }},
		{"query", func(r *http.Request, b []byte) []byte { r.URL.RawQuery = "x=1"; return b }},
		{"wrong signed profile with same key", func(r *http.Request, b []byte) []byte {
			signBearerFixtureNonce(r, b, key, now.Unix(), bearerFixtureSource, "telegram",
				bearerFixtureNonce, strings.Repeat("e", 64))
			return b
		}},
		{"wrong key", func(r *http.Request, b []byte) []byte {
			signBearerFixture(r, b, bytes.Repeat([]byte{22}, sha256.Size), now.Unix(), bearerFixtureSource, "telegram")
			return b
		}},
		{"expired", func(r *http.Request, b []byte) []byte {
			signBearerFixture(r, b, key, now.Unix()-31, bearerFixtureSource, "telegram")
			return b
		}},
		{"far future", func(r *http.Request, b []byte) []byte {
			signBearerFixture(r, b, key, now.Unix()+6, bearerFixtureSource, "telegram")
			return b
		}},
		{"wrong source", func(r *http.Request, b []byte) []byte {
			signBearerFixture(r, b, key, now.Unix(), bearerFixtureNonce, "telegram")
			return b
		}},
		{"duplicate proof", func(r *http.Request, b []byte) []byte {
			r.Header.Add(bearerEdgeProofHeader, r.Header.Get(bearerEdgeProofHeader))
			return b
		}},
		{"duplicate bearer", func(r *http.Request, b []byte) []byte {
			r.Header.Add("X-Telegram-Bot-Api-Secret-Token", bearerFixtureToken)
			return b
		}},
		{"noncanonical duplicate bearer", func(r *http.Request, b []byte) []byte {
			r.Header["x-telegram-bot-api-secret-token"] = []string{bearerFixtureToken}
			return b
		}},
		{"encoded", func(r *http.Request, b []byte) []byte { r.Header.Set("Content-Encoding", "gzip"); return b }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := httptest.NewRequest(http.MethodPost, "http://"+bearerFixtureHost+path, bytes.NewReader(raw))
			r.Header.Set("Content-Type", "application/json")
			r.Header.Set("X-Telegram-Bot-Api-Secret-Token", bearerFixtureToken)
			signBearerFixture(r, raw, key, now.Unix(), bearerFixtureSource, "telegram")
			body := tc.change(r, raw)
			if _, err := verifyBearerProviderNotification(r, bearerFixtureSource, "telegram",
				bearerFixtureToken, bearerFixtureHost, bearerFixtureProfile, key, body, now); err == nil {
				t.Fatal("tampered proof/body passed")
			}
		})
	}
	for _, body := range []string{
		`{"update_id":1,"update_id":2}`,
		`{"update_id":1,"message":{"id":1,"id":2}}`,
		`{"update_id":"1"}`, `{"update_id":1.2}`, `{"update_id":-1}`, `{"update_id":1e2}`,
		`{"update_id":1}{"update_id":2}`, `["not","object"]`,
	} {
		r := httptest.NewRequest(http.MethodPost, "http://"+bearerFixtureHost+path, strings.NewReader(body))
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("X-Telegram-Bot-Api-Secret-Token", bearerFixtureToken)
		signBearerFixture(r, []byte(body), key, now.Unix(), bearerFixtureSource, "telegram")
		if _, err := verifyBearerProviderNotification(r, bearerFixtureSource, "telegram",
			bearerFixtureToken, bearerFixtureHost, bearerFixtureProfile, key, []byte(body), now); err == nil {
			t.Fatal("ambiguous provider identity passed")
		}
	}
}

func TestVersionedBearerEdgeCredentialCannotBeRebound(t *testing.T) {
	now := time.Unix(1798488000, 0)
	key := bytes.Repeat([]byte{31}, sha256.Size)
	raw := []byte(`{"update_id":10,"message":{"text":"same body"}}`)
	path := "/ingest/v2/" + bearerFixtureSource + "/"
	r := httptest.NewRequest(http.MethodPost, "http://"+bearerFixtureHost+path, bytes.NewReader(raw))
	r.Header.Set("Content-Type", "application/json")
	r.Header.Set("X-Telegram-Bot-Api-Secret-Token", bearerFixtureToken)
	signBearerFixture(r, raw, key, now.Unix(), bearerFixtureSource, "telegram")
	other := "synthetic-different-telegram-token"
	r.Header.Set("X-Telegram-Bot-Api-Secret-Token", other)
	if !exactBearerCredential("telegram", other, r.Header) {
		t.Fatal("fixture credential is not valid")
	}
	if _, err := verifyBearerProviderNotification(r, bearerFixtureSource, "telegram", other,
		bearerFixtureHost, bearerFixtureProfile, key, raw, now); err == nil {
		t.Fatal("edge proof rebound to different otherwise-valid credential")
	}
}
