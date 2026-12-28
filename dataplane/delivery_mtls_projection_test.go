package main

import (
	"bytes"
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"testing"
	"time"
)

func TestMTLSProjectionV4ExactScopeAndNoDowngrade(t *testing.T) {
	now := time.Now()
	key := bytes.Repeat([]byte{7}, 32)
	scope := destinationScope{project: "11111111-1111-4111-8111-111111111111", destination: "22222222-2222-4222-8222-222222222222"}
	authority := mtlsProjectionAuthority{workspace: "33333333-3333-4333-8333-333333333333", environment: "production", generation: "44444444-4444-4444-8444-444444444444"}
	cert, keyPEM := newMTLSTestAuthority(t, now).issue(t, 2, mtlsClientTemplate(now))
	pair, err := parseDeliveryClientCertificate(cert, keyPEM, now)
	if err != nil {
		t.Fatal(err)
	}
	fp := sha256.Sum256(pair.Leaf.Raw)
	receiver := "https://receiver.example/webhook"
	urlDigest := sha256.Sum256([]byte(receiver))
	block, _ := aes.NewCipher(key)
	gcm, _ := cipher.NewGCM(block)
	seal := func(version string, value any) []byte {
		t.Helper()
		raw, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		nonce := make([]byte, gcm.NonceSize())
		if _, err := rand.Read(nonce); err != nil {
			t.Fatal(err)
		}
		return gcm.Seal(nonce, nonce, raw, []byte("hookstride:go-destination:"+version+":"+scope.project+":"+scope.destination))
	}
	oldPolicy := bytes.Repeat([]byte{9}, 32)
	inner := seal("v1", map[string]any{"url": receiver, "secret": "fixture", "auto_replay_policy": hex.EncodeToString(oldPolicy)})
	policy := mtlsBoundReplayPolicy(key, scope, authority.generation, oldPolicy)
	material := sealedMTLSMaterial{Workspace: authority.workspace, Project: scope.project, Destination: scope.destination, Environment: "production", Generation: authority.generation,
		ReceiverURLDigest: hex.EncodeToString(urlDigest[:]), CertificateFingerprint: hex.EncodeToString(fp[:]), IssuedAt: now.Unix(), ExpiresAt: now.Unix() + 300,
		Delivery: inner, AutoReplayPolicy: hex.EncodeToString(policy), CertificatePEM: string(cert), PrivateKeyPEM: string(keyPEM)}
	resolver, err := newProjectDeliveryResolver(scope.project, key)
	if err != nil {
		t.Fatal(err)
	}
	job := deliveryJob{destination: scope.destination, config: seal("v4", material)}
	opened, err := openMTLSProjection(key, scope, authority, job, resolver, now)
	if err != nil || opened.target.url != receiver || opened.target.scope != scope || !bytes.Equal(opened.target.autoReplayPolicy, policy) {
		t.Fatalf("unexpected projection: %v", err)
	}
	if _, err := resolver(job); err == nil {
		t.Fatal("legacy worker accepted v4 ciphertext")
	}
	for _, change := range []func(*sealedMTLSMaterial){
		func(v *sealedMTLSMaterial) { v.Workspace = scope.project },
		func(v *sealedMTLSMaterial) { v.Environment = "testing" },
		func(v *sealedMTLSMaterial) { v.Generation = scope.project },
		func(v *sealedMTLSMaterial) { v.ReceiverURLDigest = hex.EncodeToString(fp[:]) },
		func(v *sealedMTLSMaterial) { v.CertificateFingerprint = hex.EncodeToString(urlDigest[:]) },
		func(v *sealedMTLSMaterial) { v.IssuedAt = now.Unix() + 1 },
		func(v *sealedMTLSMaterial) { v.ExpiresAt = now.Unix() },
		func(v *sealedMTLSMaterial) { v.ExpiresAt = now.Unix() + 301 },
		func(v *sealedMTLSMaterial) { v.AutoReplayPolicy = hex.EncodeToString(oldPolicy) },
		func(v *sealedMTLSMaterial) { v.PrivateKeyPEM = "invalid" },
	} {
		bad := material
		change(&bad)
		job.config = seal("v4", bad)
		if _, err := openMTLSProjection(key, scope, authority, job, resolver, now); !errors.Is(err, errMTLSCredential) {
			t.Fatalf("invalid authenticated config accepted: %v", err)
		}
	}
	job.config = inner
	if _, err := openMTLSProjection(key, scope, authority, job, resolver, now); !errors.Is(err, errMTLSCredential) {
		t.Fatalf("required mTLS fell back to legacy format: %v", err)
	}
}
