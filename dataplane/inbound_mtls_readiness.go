package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"time"
)

const mtlsReadinessPath = "/private/v1/mtls-readiness"
const mtlsReadinessHost = "hookstride-mtls-readiness:8095"
const mtlsReadinessDomain = "hookstride:mtls-readiness:v1\x00"
const mtlsReadinessReceiptDomain = "hookstride:mtls-readiness-receipt:v1\x00"

type mtlsReadinessCredential struct {
	Certificate string `json:"certificate"`
	External    string `json:"external"`
	Generation  string `json:"generation"`
	Internal    string `json:"internal"`
}

type mtlsReadinessCommand struct {
	Allocation      string                    `json:"allocation"`
	AllocationEpoch int64                     `json:"allocation_epoch"`
	Credentials     []mtlsReadinessCredential `json:"credentials"`
	ExpiresAt       int64                     `json:"expires_at"`
	Handoff         string                    `json:"handoff"`
	IssuedAt        int64                     `json:"issued_at"`
	Project         string                    `json:"project"`
	RequestID       string                    `json:"request_id"`
	Target          string                    `json:"target"`
	Workspace       string                    `json:"workspace"`
}

type mtlsReadinessResult struct {
	Generation string `json:"generation"`
	Projected  bool   `json:"projected"`
}

type mtlsReadinessReceipt struct {
	Credentials []mtlsReadinessResult `json:"credentials"`
	ExpiresAt   int64                 `json:"expires_at"`
	Instance    string                `json:"instance"`
	Project     string                `json:"project"`
	Ready       bool                  `json:"ready"`
	Target      string                `json:"target"`
	Workspace   string                `json:"workspace"`
}

func validMTLSReadinessID(id string) bool {
	return mtlsIssuerUUID.MatchString(id) && id != "00000000-0000-0000-0000-000000000000"
}

func decodeMTLSReadinessDigest(raw string) ([32]byte, bool) {
	var out [32]byte
	if len(raw) != 64 || raw != strings.ToLower(raw) {
		return out, false
	}
	decoded, err := hex.DecodeString(raw)
	if err != nil || len(decoded) != len(out) {
		return out, false
	}
	copy(out[:], decoded)
	return out, true
}

func parseMTLSReadiness(body []byte, now time.Time) (mtlsReadinessCommand, bool) {
	var command mtlsReadinessCommand
	if err := json.Unmarshal(body, &command); err != nil {
		return command, false
	}
	canonical, err := json.Marshal(command)
	if err != nil || !bytes.Equal(body, canonical) ||
		command.AllocationEpoch <= 0 || command.IssuedAt < now.Unix()-15 ||
		command.IssuedAt > now.Unix()+2 || command.ExpiresAt <= now.Unix() ||
		command.ExpiresAt <= command.IssuedAt || command.ExpiresAt > command.IssuedAt+15 ||
		command.Credentials == nil || len(command.Credentials) > 10 {
		return command, false
	}
	for _, id := range []string{command.Project, command.Workspace, command.Allocation, command.Target, command.Handoff, command.RequestID} {
		if !validMTLSReadinessID(id) {
			return command, false
		}
	}
	generations := make(map[string]bool)
	for _, binding := range command.Credentials {
		if !validMTLSReadinessID(binding.Generation) || generations[binding.Generation] {
			return command, false
		}
		generations[binding.Generation] = true
		for _, digest := range []string{binding.Certificate, binding.External, binding.Internal} {
			if _, ok := decodeMTLSReadinessDigest(digest); !ok {
				return command, false
			}
		}
	}
	return command, true
}

type mtlsReadinessResolver func(context.Context, mtlsReadinessCommand) (bool, []mtlsReadinessResult, error)

func mtlsReadinessHandler(instance string, verifier ed25519.PublicKey, receiptSigner ed25519.PrivateKey, resolve mtlsReadinessResolver) http.Handler {
	slots := make(chan struct{}, 4)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "private, no-store")
		w.Header().Set("X-Hookstride-MTLS-Readiness", "v1")
		if r.Host != mtlsReadinessHost || r.Method != http.MethodPost || r.URL.Path != mtlsReadinessPath ||
			r.URL.EscapedPath() != mtlsReadinessPath || r.URL.RawQuery != "" || r.URL.ForceQuery {
			writeError(w, http.StatusNotFound, "endpoint unavailable")
			return
		}
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			writeError(w, http.StatusServiceUnavailable, "readiness unavailable")
			return
		}
		signatures := r.Header.Values("X-Hookstride-MTLS-Readiness-Signature")
		if len(signatures) != 1 || r.Header.Get("Content-Type") != "application/json" ||
			r.Header.Get("Content-Encoding") != "" {
			writeStoreError(w, errAuthorization)
			return
		}
		body, readErr := io.ReadAll(http.MaxBytesReader(w, r.Body, 8192))
		signature, sigErr := base64.RawURLEncoding.Strict().DecodeString(signatures[0])
		if readErr != nil || sigErr != nil || len(verifier) != ed25519.PublicKeySize ||
			len(signature) != ed25519.SignatureSize ||
			base64.RawURLEncoding.EncodeToString(signature) != signatures[0] ||
			!ed25519.Verify(verifier, append([]byte(mtlsReadinessDomain), body...), signature) {
			writeStoreError(w, errAuthorization)
			return
		}
		command, ok := parseMTLSReadiness(body, time.Now())
		if !ok {
			writeStoreError(w, errAuthorization)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
		defer cancel()
		ready, credentials, err := resolve(ctx, command)
		if err != nil {
			writeError(w, http.StatusServiceUnavailable, "readiness unavailable")
			return
		}
		if command.ExpiresAt <= time.Now().Unix() {
			writeStoreError(w, errAuthorization)
			return
		}
		if len(receiptSigner) != ed25519.PrivateKeySize ||
			hex.EncodeToString(receiptSigner.Public().(ed25519.PublicKey)) != instance {
			writeError(w, http.StatusServiceUnavailable, "readiness unavailable")
			return
		}
		receipt, err := json.Marshal(mtlsReadinessReceipt{
			Credentials: credentials, ExpiresAt: command.ExpiresAt, Instance: instance,
			Project: command.Project, Ready: ready, Target: command.Target, Workspace: command.Workspace,
		})
		if err != nil {
			writeError(w, http.StatusServiceUnavailable, "readiness unavailable")
			return
		}
		digest := sha256.Sum256(body)
		proof := append(append([]byte(mtlsReadinessReceiptDomain), digest[:]...), receipt...)
		w.Header().Set("X-Hookstride-MTLS-Readiness-Receipt-Signature", base64.RawURLEncoding.EncodeToString(ed25519.Sign(receiptSigner, proof)))
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write(receipt)
	})
}

func (s postgresStore) resolveMTLSReadiness(ctx context.Context, command mtlsReadinessCommand) (bool, []mtlsReadinessResult, error) {
	var ready bool
	args := []any{command.Workspace, command.Project, command.Target, command.Allocation, command.AllocationEpoch, command.Handoff}
	const query = `SELECT hookstride_data.check_inbound_mtls_readiness($1::uuid,$2::uuid,$3::uuid,$4::uuid,$5::bigint,$6::uuid)`
	if err := s.db.QueryRow(ctx, query, args...).Scan(&ready); err != nil {
		return false, nil, err
	}
	result := make([]mtlsReadinessResult, 0, len(command.Credentials))
	for _, credential := range command.Credentials {
		projection := mtlsReadinessResult{Generation: credential.Generation}
		if ready {
			certificate, _ := decodeMTLSReadinessDigest(credential.Certificate)
			external, _ := decodeMTLSReadinessDigest(credential.External)
			internal, _ := decodeMTLSReadinessDigest(credential.Internal)
			actual, err := s.boundMTLSLookup(ctx, certificate, external)
			if err != nil && !errors.Is(err, errAuthorization) {
				return false, nil, err
			}
			projection.Projected = err == nil && actual.workspace == command.Workspace &&
				actual.project == command.Project && actual.environment == "production" &&
				actual.generation == credential.Generation && actual.internal == internal
		}
		result = append(result, projection)
	}
	// If the exact scoped grant vanished during a multi-binding read, never
	// return mixed positive readiness.
	if ready {
		if err := s.db.QueryRow(ctx, query, args...).Scan(&ready); err != nil {
			return false, nil, err
		}
		if !ready {
			for i := range result {
				result[i].Projected = false
			}
		}
	}
	return ready, result, nil
}
