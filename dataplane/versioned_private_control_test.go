package main

import (
    "bytes"
    "context"
    "encoding/base64"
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

func TestVersionedPrivateControlActualHTTPS(t *testing.T) {
    baseDSN:=os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_BASE_DSN")
    if baseDSN=="" {t.Skip("requires disposable actual TLS private control fixture")}
    if os.Getenv("RUNNER_ENVIRONMENT")!="github-hosted" {t.Fatal("requires disposable hosted runner")}
    body,err:=base64.StdEncoding.Strict().DecodeString(os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_BODY"))
    if err!=nil {t.Fatal("invalid synthetic command")}
    var command versionedControlCommand
    if json.Unmarshal(body,&command)!=nil {t.Fatal("invalid synthetic command")}
    ctx,cancel:=context.WithTimeout(context.Background(),12*time.Second);defer cancel()
    cfg,err:=pgxpool.ParseConfig(baseDSN)
    if err!=nil || !strictBillingTLS(cfg.ConnConfig) || cfg.ConnConfig.Host!="127.0.0.1" ||
        cfg.ConnConfig.Port!=55432 || !strings.HasPrefix(cfg.ConnConfig.Database,"test_hookstride_ci") {
        t.Fatal("refusing non-disposable TLS fixture")
    }
    base,err:=pgxpool.NewWithConfig(ctx,cfg)
    if err!=nil {t.Fatal("base fixture unavailable")}
    defer base.Close()
    expected,err:=readBillingDatabaseIdentity(ctx,base)
    if err!=nil || expected.target!=command.Target {t.Fatal("base fixture authority unavailable")}
    runtime,err:=openPrivateControlStore(ctx,cfg.ConnConfig,expected,billingRuntimeConfig{
        target:command.Target,manifest:command.Manifest,
        privateListenerDSN:os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_LISTENER_DSN"),
        privateWriterDSN:os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_WRITER_DSN"),
    },map[string]bool{})
    if err!=nil {t.Fatal("private role fixture unavailable")}
    defer runtime.reader.Close();defer runtime.writer.Close()
    a:=api{admission:newProjectAdmission(8,8,nil)}
    private:=httptest.NewTLSServer(privateControlMux(a,http.NotFoundHandler(),runtime))
    defer private.Close()
    client:=private.Client()
    client.CheckRedirect=func(*http.Request,[]*http.Request) error{return http.ErrUseLastResponse}
    path:=privateVersionedControlPath
    wire:=command.Contract==privateControlWireContract
    if wire {path=privateControlWirePath}
    post:=func(signature string,expectedStatus int) map[string]any {
        t.Helper()
        request,err:=http.NewRequestWithContext(ctx,"POST",private.URL+path,bytes.NewReader(body))
        if err!=nil {t.Fatal("fixture request unavailable")}
        request.Host="hookstride-go-dashboard:8092"
        request.Header.Set("Content-Type","application/json")
        request.Header.Set("X-Hookstride-Control-Key",os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_KEYID"))
        request.Header.Set("X-Hookstride-Control-Proof",signature)
        response,err:=client.Do(request)
        if err!=nil {t.Fatal("private HTTPS request unavailable")}
        defer response.Body.Close()
        data,err:=io.ReadAll(io.LimitReader(response.Body,16385))
        if err!=nil || len(data)>16384 {t.Fatal("fixture response unavailable")}
        if response.StatusCode!=expectedStatus || response.Header.Get(privateVersionedControlMarker)!="1" {
            t.Fatalf("unexpected private status %d, expected %d",response.StatusCode,expectedStatus)
        }
        var receipt map[string]any
        if json.Unmarshal(data,&receipt)!=nil {t.Fatal("invalid fixture receipt")}
        return receipt
    }
    proof:=os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_SIGNATURE")
    post(strings.Repeat("A",86),http.StatusUnauthorized)
    if wire {
        first:=post(proof,http.StatusOK)
        post(proof,http.StatusUnauthorized)
        raw,err:=json.Marshal(first)
        if err!=nil {t.Fatal("wire receipt unavailable")}
        // This exact disposable receipt contains only synthetic scope metadata.
        t.Log("WIRE_RECEIPT_JSON:"+string(raw));return
    }
    firstStatus:=http.StatusCreated
    if command.Action=="bulk_replay" {firstStatus=http.StatusOK}
    first:=post(proof,firstStatus)
    duplicate:=post(proof,http.StatusOK)
    if command.Action=="quick" {
        id,ok:=first["id"].(string)
        if !ok || !exactVersionedControlID(id) || duplicate["id"]!=id ||
           first["request_id"]!=command.RequestID || first["project"]!=command.Project ||
           first["status"]!="pending" || first["event_type"]!="webhook.test" {
            t.Fatal("private Studio receipt differs")
        }
    } else if command.Action=="bulk_replay" {
        a,aOK:=first["results"].([]any);b,bOK:=duplicate["results"].([]any)
        if !aOK || !bOK || len(a)!=len(command.SourceEvents) || len(b)!=len(a) {t.Fatal("bulk count differs")}
        for i,source:=range command.SourceEvents {
            firstItem,aOK:=a[i].(map[string]any);duplicateItem,bOK:=b[i].(map[string]any)
            id,idOK:=firstItem["event_id"].(string)
            if !aOK || !bOK || !idOK || !exactVersionedControlID(id) || duplicateItem["event_id"]!=id ||
                firstItem["source_event_id"]!=source || firstItem["status"]!=float64(201) ||
                duplicateItem["status"]!=float64(200) {t.Fatal("bulk receipt differs")}
        }
    } else {
        firstItem,ok:=first["result"].(map[string]any)
        duplicateItem,duplicateOK:=duplicate["result"].(map[string]any)
        id,idOK:=firstItem["event_id"].(string)
        if !ok || !duplicateOK || !idOK || !exactVersionedControlID(id) || duplicateItem["event_id"]!=id ||
           firstItem["source_event_id"]!=command.SourceEvent || id==command.SourceEvent {
            t.Fatal("private replay receipt differs")
        }
    }
}
