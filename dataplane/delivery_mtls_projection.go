package main

import (
	"bytes"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/sha256"
	"crypto/x509"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"io"
	"time"
)

//go:embed delivery_mtls_authority.sql
var deliveryMTLSAuthoritySchema string

// The caller must obtain this exact scope and required mTLS authority from
// its durable claim and recheck its generation before dispatch. This decoder
// only accepts v4; it cannot fall back to legacy delivery formats.
type mtlsProjectionAuthority struct {
	workspace   string
	environment string
	generation  string
}

type sealedMTLSMaterial struct {
	Workspace              string `json:"workspace"`
	Project                string `json:"project"`
	Destination            string `json:"destination"`
	Environment            string `json:"environment"`
	Generation             string `json:"generation"`
	ReceiverURLDigest      string `json:"receiver_url_digest"`
	CertificateFingerprint string `json:"certificate_fingerprint"`
	IssuedAt               int64  `json:"issued_at"`
	ExpiresAt              int64  `json:"expires_at"`
	Delivery               []byte `json:"delivery"`
	AutoReplayPolicy       string `json:"auto_replay_policy"`
	CertificatePEM         string `json:"certificate_pem"`
	PrivateKeyPEM          string `json:"private_key_pem"`
}

type openedMTLSProjection struct {
	target   deliveryTarget
	material sealedMTLSMaterial
}

func mtlsBoundReplayPolicy(key []byte, scope destinationScope, generation string, policy []byte) []byte {
	if len(policy) == 0 {
		return nil
	}
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte("hookstride:auto-replay:mtls-v4:" + scope.project + ":" + scope.destination + ":" + generation + ":" + hex.EncodeToString(policy)))
	return mac.Sum(nil)
}

func openMTLSProjection(key []byte, scope destinationScope, authority mtlsProjectionAuthority, job deliveryJob, resolveInner func(deliveryJob) (deliveryTarget, error), now time.Time) (openedMTLSProjection, error) {
	if len(key) != 32 || !uuidPattern.MatchString(scope.project) || !uuidPattern.MatchString(scope.destination) ||
		!uuidPattern.MatchString(authority.workspace) || !uuidPattern.MatchString(authority.generation) || authority.environment != "production" ||
		job.destination != scope.destination || len(job.config) < 29 || len(job.config) > 256*1024 || resolveInner == nil {
		return openedMTLSProjection{}, errMTLSCredential
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return openedMTLSProjection{}, errMTLSCredential
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return openedMTLSProjection{}, errMTLSCredential
	}
	aad := []byte("hookstride:go-destination:v4:" + scope.project + ":" + scope.destination)
	raw, err := gcm.Open(nil, job.config[:gcm.NonceSize()], job.config[gcm.NonceSize():], aad)
	if err != nil {
		return openedMTLSProjection{}, errMTLSCredential
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	var m sealedMTLSMaterial
	if err := decoder.Decode(&m); err != nil || decoder.Decode(new(any)) != io.EOF ||
		m.Workspace != authority.workspace || m.Project != scope.project || m.Destination != scope.destination ||
		m.Generation != authority.generation || m.Environment != authority.environment ||
		m.IssuedAt > now.Unix() || m.IssuedAt < now.Unix()-300 || m.ExpiresAt <= now.Unix() || m.ExpiresAt > now.Unix()+300 || m.ExpiresAt <= m.IssuedAt ||
		m.ExpiresAt-m.IssuedAt > 300 || len(m.Delivery) < 29 || len(m.Delivery) > 64*1024 {
		return openedMTLSProjection{}, errMTLSCredential
	}
	pair, err := parseDeliveryClientCertificate([]byte(m.CertificatePEM), []byte(m.PrivateKeyPEM), now)
	if err != nil || pair.Leaf == nil {
		return openedMTLSProjection{}, errMTLSCredential
	}
	actual := sha256.Sum256(pair.Leaf.Raw)
	if hex.EncodeToString(actual[:]) != m.CertificateFingerprint ||
		time.Unix(m.ExpiresAt, 0).After(pair.Leaf.NotAfter) {
		return openedMTLSProjection{}, errMTLSCredential
	}
	for _, der := range pair.Certificate {
		cert, err := x509.ParseCertificate(der)
		if err != nil || time.Unix(m.ExpiresAt, 0).After(cert.NotAfter) {
			return openedMTLSProjection{}, errMTLSCredential
		}
	}
	inner := job
	inner.config = m.Delivery
	target, err := resolveInner(inner)
	if err != nil || target.scope != scope {
		return openedMTLSProjection{}, errMTLSCredential
	}
	urlDigest := sha256.Sum256([]byte(target.url))
	if hex.EncodeToString(urlDigest[:]) != m.ReceiverURLDigest {
		return openedMTLSProjection{}, errMTLSCredential
	}
	policy, err := hex.DecodeString(m.AutoReplayPolicy)
	if err != nil || !hmac.Equal(policy, mtlsBoundReplayPolicy(key, scope, m.Generation, target.autoReplayPolicy)) {
		return openedMTLSProjection{}, errMTLSCredential
	}
	target.autoReplayPolicy = policy
	return openedMTLSProjection{target: target, material: m}, nil
}
