package main

import (
	"context"
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
)

type braintreeRoundTrip func(*http.Request) (*http.Response, error)

func (f braintreeRoundTrip) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestBraintreePrivateClientBindsAuthorityAndRawForm(t *testing.T) {
	scope := braintreeSandboxScope{
		"00000000-0000-0000-0000-000000000001",
		"00000000-0000-0000-0000-000000000002",
		"00000000-0000-0000-0000-000000000003",
		"00000000-0000-0000-0000-000000000004",
	}
	token := strings.Repeat("a1", 32)
	c, err := newBraintreePrivateClient("/run/hookstride-private/braintree.sock", token, scope)
	if err != nil {
		t.Fatal(err)
	}
	const body = "bt_payload=example%2B%2F%3D&bt_signature=a%7Cb"
	calls := 0
	c.http.Transport = braintreeRoundTrip(func(r *http.Request) (*http.Response, error) {
		calls++
		if r.URL.Path != "/verify" || r.Method != http.MethodPost || r.Header.Get("Authorization") != "Bearer "+token ||
			r.Header.Get("X-Hookstride-Workspace") != scope.workspace || r.Header.Get("X-Hookstride-Project") != scope.project ||
			r.Header.Get("X-Hookstride-Source") != scope.source || r.Header.Get("X-Hookstride-Activation") != scope.activation {
			t.Fatal("invalid verifier transport scope")
		}
		raw, _ := io.ReadAll(r.Body)
		if string(raw) != body {
			t.Fatal("modified provider form body")
		}
		return &http.Response{StatusCode: 200, Header: http.Header{"Content-Type": {"application/json"}},
			Body: io.NopCloser(strings.NewReader(`{"kind":"check","occurred_at":"2026-12-20T07:00:00+00:00","receipt_key":"` + strings.Repeat("ab", 32) + `"}`))}, nil
	})
	wrong := scope
	wrong.activation = scope.source
	if _, err := c.call(context.Background(), wrong, false, []byte(body)); !errors.Is(err, errSandboxVerificationUnavailable) || calls != 0 {
		t.Fatal("scope mismatch contacted the private service")
	}
	result, err := c.call(context.Background(), scope, false, []byte(body))
	if err != nil || result.Kind != "check" || calls != 1 {
		t.Fatalf("expected scoped verified result; calls=%d err=%v", calls, err)
	}
}

func TestBraintreePrivateClientRejectsAmbiguousResponses(t *testing.T) {
	scope := braintreeSandboxScope{
		"00000000-0000-0000-0000-000000000001",
		"00000000-0000-0000-0000-000000000002",
		"00000000-0000-0000-0000-000000000003",
		"00000000-0000-0000-0000-000000000004",
	}
	c, err := newBraintreePrivateClient("/run/hookstride-private/braintree.sock", strings.Repeat("a1", 32), scope)
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		status int
		body   string
	}{
		{302, "redirect"},
		{200, `{"challenge_response":"mock","kind":"check"}`},
		{200, `{"challenge_response":"mock"} {}`},
		{200, `{"challenge_response":"mock","unexpected":1}`},
		{200, strings.Repeat(" ", 2050)},
	} {
		c.http.Transport = braintreeRoundTrip(func(r *http.Request) (*http.Response, error) {
			return &http.Response{StatusCode: tc.status, Header: http.Header{"Content-Type": {"application/json"}},
				Body: io.NopCloser(strings.NewReader(tc.body))}, nil
		})
		if _, err := c.call(context.Background(), scope, true, []byte("bt_challenge=123")); !errors.Is(err, errSandboxVerificationUnavailable) {
			t.Fatal("ambiguous response was accepted")
		}
	}
}
