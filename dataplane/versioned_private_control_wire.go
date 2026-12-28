package main

import (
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
    "unicode/utf8"
)

const privateControlWireDomain="hookstride:versioned-control-readiness:v1\x00"
const privateControlWireContract="hookstride.versioned-control-readiness.v1"
const privateControlWirePath=privateVersionedControlPath+"readiness/"

type privateWireCommand struct {
    Contract string `json:"contract"`
    Challenge string `json:"challenge"`
    Target string `json:"target"`
    Manifest string `json:"manifest"`
    IssuedAt int64 `json:"issued_at"`
    ExpiresAt int64 `json:"expires_at"`
}

func verifyPrivateWireCommand(body []byte,keyID,proof string,public ed25519.PublicKey,now time.Time) (privateWireCommand,error) {
    var command privateWireCommand
    if len(body)==0 || len(body)>4096 || !utf8.Valid(body) || len(public)!=ed25519.PublicKeySize || len(keyID)!=64 || len(proof)!=86 {
        return command,errAuthorization
    }
    digest:=sha256.Sum256(public)
    signature,err:=base64.RawURLEncoding.Strict().DecodeString(proof)
    if err!=nil || len(signature)!=ed25519.SignatureSize || base64.RawURLEncoding.EncodeToString(signature)!=proof ||
        hex.EncodeToString(digest[:])!=keyID || !ed25519.Verify(public,append([]byte(privateControlWireDomain),body...),signature) {
        return command,errAuthorization
    }
    fields,err:=uniqueControlFields(body)
    if err!=nil || len(fields)!=6 {return command,errAuthorization}
    for _,key:=range []string{"contract","challenge","target","manifest","issued_at","expires_at"} {
        if !fields[key] {return command,errAuthorization}
    }
    if json.Unmarshal(body,&command)!=nil || command.Contract!=privateControlWireContract ||
        !exactVersionedControlID(command.Challenge) || !exactVersionedControlID(command.Target) ||
        !validBillingManifest(command.Manifest) || command.IssuedAt>now.Unix()+2 ||
        command.ExpiresAt<=command.IssuedAt || command.ExpiresAt>command.IssuedAt+15 ||
        command.ExpiresAt<=now.Unix() {return command,errAuthorization}
    return command,nil
}

func (s privateControlStore) proveWire(ctx context.Context,command privateWireCommand,keyID string) (map[string]any,error) {
    var nonce []byte
    if err:=s.reader.QueryRow(ctx,`
        SELECT hookstride_data.versioned_private_control_wire_observe($1::uuid,$2::uuid,$3,$4,$5,$6)`,
        command.Challenge,command.Target,command.Manifest,keyID,command.IssuedAt,command.ExpiresAt).Scan(&nonce);err!=nil || len(nonce)!=32 {
        if err==nil {err=errors.New("private wire proof unavailable")}
        return nil,privateControlStoreError(err)
    }
    var challenge,target,manifest,key string
    var observed time.Time
    if err:=s.writer.QueryRow(ctx,`
        SELECT challenge_id::text,target_id::text,runtime_manifest_digest,key_id,observed_at
        FROM hookstride_data.versioned_private_control_wire_record($1::bytea)`,nonce).Scan(
        &challenge,&target,&manifest,&key,&observed);err!=nil {
        return nil,privateControlStoreError(err)
    }
    if challenge!=command.Challenge || target!=command.Target || manifest!=command.Manifest ||
        key!=keyID || observed.IsZero() || observed.After(time.Now().Add(2*time.Second)) {
        return nil,errors.New("private wire receipt differs")
    }
    return map[string]any{"contract":privateControlWireContract,"challenge":challenge,
        "target":target,"manifest":manifest,"key_id":key,"observed_at":observed.UTC()},nil
}

func (s privateControlStore) wireHandler(w http.ResponseWriter,r *http.Request) {
    w.Header().Set("Cache-Control","private, no-store")
    w.Header().Set("X-Hookstride-Data-Plane","go")
    w.Header().Set(privateVersionedControlMarker,"1")
    keys,proofs:=r.Header.Values("X-Hookstride-Control-Key"),r.Header.Values("X-Hookstride-Control-Proof")
    if len(keys)!=1 || len(keys[0])!=64 || len(proofs)!=1 || len(proofs[0])!=86 ||
        r.Host!="hookstride-go-dashboard:8092" || r.Header.Get("Content-Type")!="application/json" ||
        r.Header.Get("Content-Encoding")!="" || r.Header.Get("Authorization")!="" ||
        r.URL.RawQuery!="" || r.URL.ForceQuery {
        writeStoreError(w,errAuthorization);return
    }
    body,err:=io.ReadAll(http.MaxBytesReader(w,r.Body,4096))
    if err!=nil {writeError(w,http.StatusBadRequest,"invalid private readiness challenge");return}
    lookup,cancel:=context.WithTimeout(r.Context(),2*time.Second)
    public,err:=s.verifier(lookup);cancel()
    if err!=nil {writeStoreError(w,err);return}
    command,err:=verifyPrivateWireCommand(body,keys[0],proofs[0],public,time.Now())
    if err!=nil || command.Target!=s.target || command.Manifest!=s.manifest {
        writeStoreError(w,errAuthorization);return
    }
    ctx,cancel:=context.WithDeadline(r.Context(),time.Unix(command.ExpiresAt,0));defer cancel()
    receipt,err:=s.proveWire(ctx,command,keys[0])
    if err!=nil {writeStoreError(w,err);return}
    writeJSON(w,http.StatusOK,receipt)
}
