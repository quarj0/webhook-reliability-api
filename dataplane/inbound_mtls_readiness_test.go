package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestInboundMTLSPrivateReadinessSignedScope(t *testing.T) {
	public, private, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	_, wrong, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	instance := strings.Repeat("a", 64)
	credential := mtlsReadinessCredential{
		Certificate: strings.Repeat("1", 64), External: strings.Repeat("2", 64),
		Internal: strings.Repeat("3", 64), Generation: issuerFixtureRequest,
	}
	now := time.Now().Unix()
	command := mtlsReadinessCommand{
		Allocation: issuerFixtureAuthority, AllocationEpoch: 1, Handoff: issuerFixtureEpoch,
		Project: inboundFixtureProject, Workspace: issuerFixtureWorkspace,
		Target: "10000000-0000-4000-8000-000000000015",
		IssuedAt: now, ExpiresAt: now + 15, Credentials: []mtlsReadinessCredential{credential},
	}
	calls := 0
	handler := mtlsReadinessHandler(instance, public, func(_ context.Context, scoped mtlsReadinessCommand) (bool, []mtlsReadinessResult, error) {
		calls++
		if scoped.Workspace != command.Workspace || scoped.Project != command.Project {
			return false, []mtlsReadinessResult{{Generation: credential.Generation}}, nil
		}
		return true, []mtlsReadinessResult{{Generation: credential.Generation, Projected: true}}, nil
	})
	send := func(cmd mtlsReadinessCommand, signer ed25519.PrivateKey, host string) *httptest.ResponseRecorder {
		t.Helper()
		body, _ := json.Marshal(cmd)
		sig := ed25519.Sign(signer, append([]byte(mtlsReadinessDomain), body...))
		req := httptest.NewRequest(http.MethodPost, "http://"+host+mtlsReadinessPath, bytes.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Hookstride-MTLS-Readiness-Signature", base64.RawURLEncoding.EncodeToString(sig))
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, req)
		return response
	}
	if got := send(command, wrong, mtlsReadinessHost); got.Code != 401 {
		t.Fatal("wrong signer accepted")
	}
	if got := send(command, private, "api-dev.hookstride.com"); got.Code != 404 {
		t.Fatal("ordinary API host accepted")
	}
	stale := command
	stale.IssuedAt -= 30
	if got := send(stale, private, mtlsReadinessHost); got.Code != 401 {
		t.Fatal("stale command accepted")
	}
	duplicate := command
	duplicate.Credentials = append(duplicate.Credentials, credential)
	if got := send(duplicate, private, mtlsReadinessHost); got.Code != 401 {
		t.Fatal("duplicate credentials accepted")
	}
	if calls != 0 {
		t.Fatal("invalid private requests reached resolver")
	}
	result := send(command, private, mtlsReadinessHost)
	var receipt mtlsReadinessReceipt
	if result.Code != 200 || json.Unmarshal(result.Body.Bytes(), &receipt) != nil ||
		!receipt.Ready || receipt.Instance != instance || receipt.Workspace != command.Workspace ||
		len(receipt.Credentials) != 1 || !receipt.Credentials[0].Projected {
		t.Fatal("exact private readiness missing")
	}
	if strings.Contains(result.Body.String(), credential.External) || strings.Contains(result.Body.String(), credential.Internal) {
		t.Fatal("digest leaked in readiness receipt")
	}
	foreign := command
	foreign.Workspace = issuerFixtureEpoch
	result = send(foreign, private, mtlsReadinessHost)
	if result.Code != 200 || json.Unmarshal(result.Body.Bytes(), &receipt) != nil || receipt.Ready || receipt.Credentials[0].Projected {
		t.Fatal("foreign project projected")
	}
}
