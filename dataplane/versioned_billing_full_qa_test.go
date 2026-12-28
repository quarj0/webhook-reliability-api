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
    "io"
    "net/http"
    "net/http/httptest"
    "os"
    "strings"
    "testing"
    "time"

    "github.com/jackc/pgx/v5/pgxpool"
)

func TestVersionedBillingQAMTLSRuntimeWire(t *testing.T) {
    readerDSN:=os.Getenv("HOOKSTRIDE_BILLING_QA_MTLS_READER_DSN")
    if readerDSN=="" {t.Skip("requires exact disposable full billing QA")}
    if os.Getenv("RUNNER_ENVIRONMENT")!="github-hosted" {t.Fatal("requires hosted fixture")}
    ctx,cancel:=context.WithTimeout(context.Background(),15*time.Second);defer cancel()
    open:=func(dsn,login string)*pgxpool.Pool{
        cfg,err:=pgxpool.ParseConfig(dsn)
        if err!=nil || !strictBillingTLS(cfg.ConnConfig) || cfg.ConnConfig.Host!="127.0.0.1" ||
            cfg.ConnConfig.Port!=55432 || cfg.ConnConfig.User!=login ||
            !strings.HasPrefix(cfg.ConnConfig.Database,"test_hookstride_ci") {
            t.Fatal("refusing non-disposable role")
        }
        pool,err:=pgxpool.NewWithConfig(ctx,cfg)
        if err!=nil {t.Fatal("exact TLS role unavailable")}
        t.Cleanup(pool.Close)
        return pool
    }
    reader:=open(readerDSN,"billing_full_qa_mtls_listener")
    writer:=open(os.Getenv("HOOKSTRIDE_BILLING_QA_MTLS_WRITER_DSN"),"billing_full_qa_mtls_writer")
    target,manifest:=os.Getenv("HOOKSTRIDE_BILLING_QA_TARGET"),os.Getenv("HOOKSTRIDE_BILLING_QA_MANIFEST")
    if !exactVersionedControlID(target) || !validBillingManifest(manifest) {t.Fatal("exact QA identity missing")}
    a,err:=readBillingDatabaseIdentity(ctx,reader)
    if err!=nil || a.target!=target {t.Fatal("reader physical scope unavailable")}
    b,err:=readBillingDatabaseIdentity(ctx,writer)
    if err!=nil || a!=b {t.Fatal("writer physical scope differs")}
    issuerPublic,issuer,err:=ed25519.GenerateKey(rand.Reader)
    if err!=nil {t.Fatal("synthetic issuer unavailable")}
    instancePublic,instance,err:=ed25519.GenerateKey(rand.Reader)
    if err!=nil {t.Fatal("synthetic instance unavailable")}
    instanceID:=hex.EncodeToString(instancePublic)
    cmd:=versionedMTLSRuntimeCommand{
        Contract:versionedMTLSRuntimeContract,ExpiresAt:time.Now().Unix()+15,Instance:instanceID,
        IssuedAt:time.Now().Unix(),Manifest:manifest,RequestID:"10000000-0000-4000-8000-000000000010",Target:target,
    }
    cmd.ExpiresAt=cmd.IssuedAt+15
    raw,err:=json.Marshal(cmd)
    if err!=nil {t.Fatal("synthetic command unavailable")}
    proof:=ed25519.Sign(issuer,append([]byte(versionedMTLSRuntimeDomain),raw...))
    handler:=versionedMTLSRuntimeReadinessHandler(instanceID,issuerPublic,instance,versionedMTLSReadinessStore{reader,writer}.runtime)
    server:=httptest.NewTLSServer(handler);defer server.Close()
    request,err:=http.NewRequestWithContext(ctx,"POST",server.URL+versionedMTLSRuntimePath,bytes.NewReader(raw))
    if err!=nil {t.Fatal("fixture request unavailable")}
    request.Host=mtlsReadinessHost
    request.Header.Set("Content-Type","application/json")
    request.Header.Set("X-Hookstride-MTLS-Readiness-Signature",base64.RawURLEncoding.EncodeToString(proof))
    response,err:=server.Client().Do(request)
    if err!=nil {t.Fatal("actual private TLS route unavailable")}
    defer response.Body.Close()
    receipt,err:=io.ReadAll(io.LimitReader(response.Body,1025))
    signature,_:=base64.RawURLEncoding.DecodeString(response.Header.Get("X-Hookstride-MTLS-Readiness-Receipt-Signature"))
    digest:=sha256.Sum256(raw)
    if err!=nil || response.StatusCode!=200 || len(receipt)>1024 ||
        !ed25519.Verify(instancePublic,append(append([]byte(versionedMTLSRuntimeReceiptDomain),digest[:]...),receipt...),signature) {
        t.Fatal("exact actual role receipt unavailable")
    }
    // This is a synthetic external edge identity for the combined QA;
    // separate client-certificate HTTPS fixture checks real edge binding.
    envelope,_:=json.Marshal(map[string]string{
        "command":base64.StdEncoding.EncodeToString(raw),"receipt":base64.StdEncoding.EncodeToString(receipt),
        "proof":base64.StdEncoding.EncodeToString(signature),
    })
    t.Log("MTLS_RUNTIME_RECEIPT_JSON:"+string(envelope))
}
