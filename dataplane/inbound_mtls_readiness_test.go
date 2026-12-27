package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"net"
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
	instancePublic, instanceSigner, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	instance := hex.EncodeToString(instancePublic)
	credential := mtlsReadinessCredential{
		Certificate: strings.Repeat("1", 64), External: strings.Repeat("2", 64),
		Internal: strings.Repeat("3", 64), Generation: issuerFixtureRequest,
	}
	now := time.Now().Unix()
	command := mtlsReadinessCommand{
		Allocation: issuerFixtureAuthority, AllocationEpoch: 1, Handoff: issuerFixtureEpoch,
		Project: inboundFixtureProject, Workspace: issuerFixtureWorkspace,
		Target: "10000000-0000-4000-8000-000000000015",
		RequestID: "10000000-0000-4000-8000-000000000016",
		IssuedAt: now, ExpiresAt: now + 15, Credentials: []mtlsReadinessCredential{credential},
	}
	calls := 0
	handler := mtlsReadinessHandler(instance, public, instanceSigner, func(_ context.Context, scoped mtlsReadinessCommand) (bool, []mtlsReadinessResult, error) {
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
		receipt.Target != command.Target || receipt.ExpiresAt != command.ExpiresAt ||
		len(receipt.Credentials) != 1 || !receipt.Credentials[0].Projected {
		t.Fatal("exact private readiness missing")
	}
	requestBytes, _ := json.Marshal(command)
	digest := sha256.Sum256(requestBytes)
	proof, err := base64.RawURLEncoding.DecodeString(result.Header().Get("X-Hookstride-MTLS-Readiness-Receipt-Signature"))
	material := append(append([]byte(mtlsReadinessReceiptDomain), digest[:]...), result.Body.Bytes()...)
	if err != nil || !ed25519.Verify(instancePublic, material, proof) {
		t.Fatal("private receipt not bound to actual attested process and exact request")
	}
	tampered := append(append([]byte{}, material...), 'x')
	if ed25519.Verify(instancePublic, tampered, proof) {
		t.Fatal("tampered receipt verified")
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

func TestInboundMTLSReadinessBindOnlyPrivateAlias(t *testing.T) {
	ip, network, err := net.ParseCIDR("172.30.5.6/24")
	if err != nil {
		t.Fatal(err)
	}
	network.IP = ip
	local := []net.Addr{network}
	if got, err := checkedMTLSReadinessAddress([]net.IPAddr{{IP: ip}}, local); err != nil || got != "172.30.5.6:8095" {
		t.Fatal("exact private interface unavailable")
	}
	for _, invalid := range [][]net.IPAddr{
		nil,
		{{IP: net.ParseIP("127.0.0.1")}},
		{{IP: net.ParseIP("8.8.8.8")}},
		{{IP: net.ParseIP("172.30.5.7")}},
		{{IP: ip}, {IP: net.ParseIP("172.30.5.7")}},
	} {
		if _, err := checkedMTLSReadinessAddress(invalid, local); err == nil {
			t.Fatal("readiness bound to ambiguous, public or unrelated network")
		}
	}
}
