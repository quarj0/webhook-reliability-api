package main

import (
 "bytes"
 "context"
 "crypto/ed25519"
 "crypto/sha256"
 "encoding/base64"
 "encoding/hex"
 "encoding/json"
 "io"
 "net/http"
 "time"
 "github.com/jackc/pgx/v5/pgxpool"
)
const mtlsReadinessPathV2 = "/private/v2/mtls-readiness"
const mtlsReadinessDomainV2 = "hookstride:mtls-readiness:v2\x00"
const mtlsReadinessReceiptDomainV2 = "hookstride:mtls-readiness-receipt:v2\x00"
type mtlsReadinessCommandV2 struct {
 AuthoritySHA256 string `json:"authority_sha256"`
 ConfigGeneration int64 `json:"config_generation"`
 Credentials []mtlsReadinessCredential `json:"credentials"`
 ExpiresAt int64 `json:"expires_at"`
 Handoff string `json:"handoff"`
 IssuedAt int64 `json:"issued_at"`
 Manifest string `json:"manifest"`
 Project string `json:"project"`
 RequestID string `json:"request_id"`
 Target string `json:"target"`
 Workspace string `json:"workspace"`
}
func parseMTLSReadinessV2(body []byte, now time.Time) (mtlsReadinessCommandV2, bool) {
	var command mtlsReadinessCommandV2
	if err := json.Unmarshal(body, &command); err != nil {
		return command, false
	}
	canonical, err := json.Marshal(command)
	if err != nil || !bytes.Equal(body, canonical) ||
		command.ConfigGeneration <= 0 || !validBillingManifest(command.Manifest) || !validBillingManifest(command.AuthoritySHA256) || command.IssuedAt < now.Unix()-15 ||
		command.IssuedAt > now.Unix()+2 || command.ExpiresAt <= now.Unix() ||
		command.ExpiresAt <= command.IssuedAt || command.ExpiresAt > command.IssuedAt+15 ||
		command.Credentials == nil || len(command.Credentials) > 10 {
		return command, false
	}
	for _, id := range []string{command.Project, command.Workspace, command.Target, command.Handoff, command.RequestID} {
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


type mtlsReadinessResolverV2 func(context.Context, mtlsReadinessCommandV2) (bool, []mtlsReadinessResult, error)
func versionedMTLSReadinessHandler(instance string, verifier ed25519.PublicKey, receiptSigner ed25519.PrivateKey, resolve mtlsReadinessResolverV2) http.Handler {
	slots := make(chan struct{}, 4)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "private, no-store")
		w.Header().Set("X-Hookstride-MTLS-Readiness", "v2")
		if r.Host != mtlsReadinessHost || r.Method != http.MethodPost || r.URL.Path != mtlsReadinessPathV2 ||
			r.URL.EscapedPath() != mtlsReadinessPathV2 || r.URL.RawQuery != "" || r.URL.ForceQuery {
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
			!ed25519.Verify(verifier, append([]byte(mtlsReadinessDomainV2), body...), signature) {
			writeStoreError(w, errAuthorization)
			return
		}
		command, ok := parseMTLSReadinessV2(body, time.Now())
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
		proof := append(append([]byte(mtlsReadinessReceiptDomainV2), digest[:]...), receipt...)
		w.Header().Set("X-Hookstride-MTLS-Readiness-Receipt-Signature", base64.RawURLEncoding.EncodeToString(ed25519.Sign(receiptSigner, proof)))
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write(receipt)
	})
}

type versionedMTLSReadinessStore struct { reader, writer *pgxpool.Pool }
func (s versionedMTLSReadinessStore) resolve(ctx context.Context, command mtlsReadinessCommandV2) (bool, []mtlsReadinessResult, error) {
 var ready bool
 args:=[]any{command.Workspace,command.Project,command.Target,command.Manifest,command.Handoff,command.ConfigGeneration,command.AuthoritySHA256}
 check:=func() error {
  pin,err:=versionedMTLSRole(ctx,s.writer,"mtls_writer")
  if err!=nil || pin.target!=command.Target || pin.manifest!=command.Manifest {ready=false;return err}
  return s.reader.QueryRow(ctx,"SELECT hookstride_data.check_versioned_mtls_client_readiness($1::uuid,$2::uuid,$3::uuid,$4,$5::uuid,$6,$7)",args...).Scan(&ready)
 }
 if err:=check();err!=nil{return false,nil,err}
 result:=make([]mtlsReadinessResult,0,len(command.Credentials))
 for _,binding:=range command.Credentials{
  projected:=mtlsReadinessResult{Generation:binding.Generation}
  if ready{
   cert,_:=decodeMTLSReadinessDigest(binding.Certificate); external,_:=decodeMTLSReadinessDigest(binding.External);internal,_:=decodeMTLSReadinessDigest(binding.Internal)
   if err:=s.reader.QueryRow(ctx,"SELECT hookstride_data.observe_versioned_mtls_client_binding($1,$2,$3,$4::uuid,$5::uuid,$6::uuid)",external[:],cert[:],internal[:],command.Workspace,command.Project,binding.Generation).Scan(&projected.Projected);err!=nil{return false,nil,err}
  }
  result=append(result,projected)
 }
 if ready{if err:=check();err!=nil{return false,nil,err};if !ready{for i:=range result{result[i].Projected=false}}}
 return ready,result,nil
}
