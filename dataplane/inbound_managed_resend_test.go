package main

import (
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestManagedResendIngress(t *testing.T) {
	secret := "whsec_" + base64.StdEncoding.EncodeToString([]byte("0123456789abcdef"))
	if validManagedSourceCredentials(inboundSource{Provider: "resend", Secret: secret}) {
		t.Fatal("Resend must have at least one route")
	}
	source := inboundSource{
		Provider: "resend",
		Secret:   secret,
		Routes:   []inboundRoute{{Pattern: "*"}},
	}
	if !validManagedSourceCredentials(source) {
		t.Fatal("valid Resend credentials and route must be accepted")
	}
	source.Secret = "whsec_this-is-not-valid-base64"
	if validManagedSourceCredentials(source) {
		t.Fatal("malformed Resend secret must fail closed")
	}
	source.Secret = secret
	source.Provider = "unrecognized"
	if validManagedSourceCredentials(source) {
		t.Fatal("unknown managed provider must fail closed")
	}
	enabled := api{managedSources: &managedInboundSources{}, publicManagedIngress: true}
	disabled := enabled
	disabled.publicManagedIngress = false
	for _, test := range []struct {
		api    api
		marker string
	}{
		{enabled, "1"},
		{disabled, ""},
	} {
		w := httptest.NewRecorder()
		test.api.routes().ServeHTTP(w, httptest.NewRequest(http.MethodPost, "/go/ingest/v1/not-a-source/", nil))
		if w.Code != http.StatusNotFound || w.Header().Get("X-Hookstride-Resend-Ingress") != test.marker {
			t.Fatalf("unexpected managed route response: %d, marker %q", w.Code, w.Header().Get("X-Hookstride-Resend-Ingress"))
		}
	}
}
