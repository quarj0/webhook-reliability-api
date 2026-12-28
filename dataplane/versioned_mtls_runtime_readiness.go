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
    "time"
)

const versionedMTLSRuntimePath="/private/v2/mtls-runtime-readiness"
const versionedMTLSRuntimeDomain="hookstride:mtls-runtime-readiness:v1\x00"
const versionedMTLSRuntimeReceiptDomain="hookstride:mtls-runtime-readiness-receipt:v1\x00"
const versionedMTLSRuntimeContract="hookstride.mtls-runtime-readiness.v1"

type versionedMTLSRuntimeCommand struct {
    Contract string `json:"contract"`
    ExpiresAt int64 `json:"expires_at"`
    Instance string `json:"instance"`
    IssuedAt int64 `json:"issued_at"`
    Manifest string `json:"manifest"`
    RequestID string `json:"request_id"`
    Target string `json:"target"`
}
type versionedMTLSRuntimeReceipt struct {
    Contract string `json:"contract"`
    Instance string `json:"instance"`
    LeaseUntil int64 `json:"lease_until"`
    Manifest string `json:"manifest"`
    ObservedAt int64 `json:"observed_at"`
    RequestID string `json:"request_id"`
    Target string `json:"target"`
}
type versionedMTLSRuntimeResolver func(context.Context,string,string) (time.Time,error)

func (s versionedMTLSReadinessStore) runtime(ctx context.Context,target,manifest string) (time.Time,error) {
    // Actual distinct restricted TLS connection acquisition and current
    // role/physical pins are verified separately, never inferred from one.
    reader,err:=versionedMTLSRole(ctx,s.reader,"mtls_listener")
    if err!=nil || reader.target!=target || reader.manifest!=manifest {return time.Time{},errMTLSInboundConfig}
    writer,err:=versionedMTLSRole(ctx,s.writer,"mtls_writer")
    if err!=nil || writer.target!=target || writer.manifest!=manifest {return time.Time{},errMTLSInboundConfig}
    deadline:=reader.deadline
    if writer.deadline.Before(deadline) {deadline=writer.deadline}
    if !deadline.After(time.Now()) {return time.Time{},errMTLSInboundConfig}
    return deadline,nil
}

func versionedMTLSRuntimeReadinessHandler(instance string,verifier ed25519.PublicKey,receiptSigner ed25519.PrivateKey,resolve versionedMTLSRuntimeResolver) http.Handler {
    return bounded(make(chan struct{},1),func(w http.ResponseWriter,r *http.Request){
        w.Header().Set("Cache-Control","private, no-store")
        w.Header().Set("X-Hookstride-MTLS-Readiness","runtime-v1")
        if r.Host!=mtlsReadinessHost || r.Method!=http.MethodPost || r.URL.Path!=versionedMTLSRuntimePath ||
            r.URL.EscapedPath()!=versionedMTLSRuntimePath || r.URL.RawQuery!="" || r.URL.ForceQuery {
            writeError(w,http.StatusNotFound,"endpoint unavailable");return
        }
        signatures:=r.Header.Values("X-Hookstride-MTLS-Readiness-Signature")
        if len(signatures)!=1 || r.Header.Get("Content-Type")!="application/json" || r.Header.Get("Content-Encoding")!="" {
            writeStoreError(w,errAuthorization);return
        }
        body,readErr:=io.ReadAll(http.MaxBytesReader(w,r.Body,4096))
        signature,sigErr:=base64.RawURLEncoding.Strict().DecodeString(signatures[0])
        if readErr!=nil || sigErr!=nil || len(verifier)!=ed25519.PublicKeySize || len(signature)!=ed25519.SignatureSize ||
            base64.RawURLEncoding.EncodeToString(signature)!=signatures[0] ||
            !ed25519.Verify(verifier,append([]byte(versionedMTLSRuntimeDomain),body...),signature) {
            writeStoreError(w,errAuthorization);return
        }
        var command versionedMTLSRuntimeCommand
        if json.Unmarshal(body,&command)!=nil {writeStoreError(w,errAuthorization);return}
        canonical,err:=json.Marshal(command)
        now:=time.Now().Unix()
        if err!=nil || !bytes.Equal(body,canonical) || command.Contract!=versionedMTLSRuntimeContract ||
            command.Instance!=instance || !validBillingManifest(instance) ||
            !validBillingManifest(command.Manifest) || !exactVersionedControlID(command.Target) ||
            !exactVersionedControlID(command.RequestID) || command.IssuedAt>now+2 ||
            command.ExpiresAt<=now || command.ExpiresAt<=command.IssuedAt ||
            command.ExpiresAt>command.IssuedAt+15 {
            writeStoreError(w,errAuthorization);return
        }
        ctx,cancel:=context.WithTimeout(r.Context(),2*time.Second);defer cancel()
        deadline,err:=resolve(ctx,command.Target,command.Manifest)
        observed:=time.Now()
        if err!=nil || command.ExpiresAt<=observed.Unix() || !deadline.After(observed) ||
            len(receiptSigner)!=ed25519.PrivateKeySize ||
            hex.EncodeToString(receiptSigner.Public().(ed25519.PublicKey))!=instance {
            writeStoreError(w,errors.New("mTLS runtime readiness unavailable"));return
        }
        horizon:=observed.Add(90*time.Second)
        if deadline.Before(horizon) {horizon=deadline}
        if horizon.Unix()<=observed.Unix() {writeStoreError(w,errors.New("mTLS runtime readiness unavailable"));return}
        receipt,err:=json.Marshal(versionedMTLSRuntimeReceipt{
            Contract:versionedMTLSRuntimeContract,Instance:instance,LeaseUntil:horizon.Unix(),
            Manifest:command.Manifest,ObservedAt:observed.Unix(),RequestID:command.RequestID,Target:command.Target,
        })
        if err!=nil {writeStoreError(w,errors.New("mTLS runtime readiness unavailable"));return}
        digest:=sha256.Sum256(body)
        proof:=append(append([]byte(versionedMTLSRuntimeReceiptDomain),digest[:]...),receipt...)
        w.Header().Set("X-Hookstride-MTLS-Readiness-Receipt-Signature",base64.RawURLEncoding.EncodeToString(ed25519.Sign(receiptSigner,proof)))
        w.Header().Set("Content-Type","application/json")
        _,_=w.Write(receipt)
    })
}
