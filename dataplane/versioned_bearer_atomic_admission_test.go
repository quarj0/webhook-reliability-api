package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

// This fixture uses actual sealed source configuration, the distinct
// verify-full PostgreSQL admission role, real synthetic TLS edge and the
// shared funded intake transaction. It never invokes an external provider.
func TestVersionedBearerAtomicAdmissionHTTPS(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_BEARER_ADMISSION_DSN")
	if dsn == "" {
		t.Skip("disposable bearer admission fixture only")
	}
	if os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
		t.Fatal("disposable hosted fixture required")
	}
	holdMode := os.Getenv("HOOKSTRIDE_BEARER_ADMISSION_MODE") == "hold"
	sourceID := os.Getenv("HOOKSTRIDE_BEARER_ADMISSION_SOURCE")
	project := os.Getenv("HOOKSTRIDE_BEARER_ADMISSION_PROJECT")
	provider := os.Getenv("HOOKSTRIDE_BEARER_ADMISSION_PROVIDER")
	target := os.Getenv("HOOKSTRIDE_BEARER_ADMISSION_TARGET")
	manifest := os.Getenv("HOOKSTRIDE_BEARER_ADMISSION_MANIFEST")
	profile := os.Getenv("HOOKSTRIDE_BEARER_ADMISSION_PROFILE")
	if !uuidPattern.MatchString(sourceID) || !uuidPattern.MatchString(project) ||
		!uuidPattern.MatchString(target) || !bearerProfilePattern.MatchString(profile) {
		t.Fatal("invalid synthetic admission scope")
	}
	ctx,cancel:=context.WithTimeout(context.Background(),20*time.Second)
	defer cancel()
	pool,err:=pgxpool.New(ctx,dsn)
	if err!=nil {t.Fatal("bearer admission connection unavailable")}
	defer pool.Close()
	var deadline time.Time
	if err=pool.QueryRow(ctx,`
		SELECT hookstride_data.versioned_bearer_admission_heartbeat($1::uuid,$2::text)`,
		target,manifest).Scan(&deadline);err!=nil||!deadline.After(time.Now()){
		t.Fatal("actual admission heartbeat unavailable")
	}
	var tls bool
	if err=pool.QueryRow(ctx,"SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()").Scan(&tls);err!=nil||!tls {
		t.Fatal("admission connection is not TLS")
	}
	managed,err:=newManagedInbound(pool,"",base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{'i'},32)),true)
	if err!=nil {t.Fatal("sealed source reader unavailable")}
	managed.versionedSnapshot=func(ctx context.Context,source,expected string)(string,string,[]byte,error){
		var scoped,activation string
		var snapshot []byte
		var err=pool.QueryRow(ctx,`
			SELECT project_id,activation_id,config
			FROM hookstride_data.versioned_bearer_inbound_snapshot($1::uuid,$2::uuid)`,
			source,expected).Scan(&scoped,&activation,&snapshot)
		return scoped,activation,snapshot,err
	}
	source,ok,err:=managed.getForProject(ctx,sourceID,project)
	if err!=nil||!ok||source.Provider!=provider {t.Fatal("actual sealed bearer source unavailable")}
	credential:=source.Secret
	header:=bearerCredentialHeader(provider)
	var raw []byte
	switch provider {
	case "telegram":
		raw=[]byte(`{"update_id":64231,"message":{"payload":"`+strings.Repeat("x",65536)+`"}}`)
	case "chargebee":
		raw=[]byte(`{"id":"ev_atomic_fixture","event_type":"subscription_created","content":{"payload":"`+
			strings.Repeat("x",65536)+`"}}`)
	default:
		t.Fatal("unsupported synthetic provider")
	}
	if holdMode {
		if provider!="telegram" {t.Fatal("held fixture requires Telegram")}
		raw=[]byte(`{"update_id":64232,"message":{"payload":"`+strings.Repeat("x",65536)+`"}}`)
	}
	key:=bytes.Repeat([]byte{19},32)
	path:="/ingest/v2/"+sourceID+"/"
	origin:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		body,err:=io.ReadAll(http.MaxBytesReader(w,r.Body,maxPayload))
		if err!=nil {http.Error(w,"invalid",400);return}
		current,ok,err:=managed.getForProject(r.Context(),sourceID,project)
		if err!=nil||!ok {http.Error(w,"scope unavailable",503);return}
		got,err:=verifyBearerProviderNotification(r,sourceID,provider,current.Secret,
			bearerFixtureHost,profile,key,body,time.Now())
		if err!=nil {http.Error(w,"rejected",401);return}
		var fields map[string]json.RawMessage
		if json.Unmarshal(body,&fields)!=nil {http.Error(w,"invalid",400);return}
		msg,err:=routeInboundMessage(current,inboundMessage{
			Key:got.key,Type:got.eventType,Fingerprint:got.fingerprint,Body:body,
		},fields)
		if err!=nil {http.Error(w,"route rejected",400);return}
		snapshot:=sha256.Sum256(current.snapshot)
		var encoded []byte
		err=pool.QueryRow(r.Context(),`
			SELECT result FROM hookstride_data.versioned_bearer_accept_inbound(
			 $1::uuid,$2::uuid,$3::uuid,$4::bytea,$5::text,$6::text,$7::text,$8::text,$9::text[],
			 $10::uuid,$11::bytea,$12::timestamptz,$13::text,$14::text)`,
			sourceID,project,current.activation,snapshot[:],provider,string(body),got.key,got.eventType,
			append([]string{},msg.Destinations...),got.edgeNonce,got.edgeProofDigest[:],got.edgeIssuedAt,bearerFixtureHost,
			got.edgeProfile).Scan(&encoded)
		if err!=nil {
			var pgErr *pgconn.PgError
			if errors.As(err,&pgErr)&&pgErr.Code=="HS409" {http.Error(w,"conflict",409);return}
			if errors.As(err,&pgErr){t.Errorf("actual bearer admission refused SQLSTATE %s",pgErr.Code)}
			http.Error(w,"unavailable",503);return
		}
		var receipt inboundResult
		if json.Unmarshal(encoded,&receipt)!=nil {http.Error(w,"invalid receipt",503);return}
		status:=http.StatusOK
		if receipt.Status=="held_for_credits"&&!receipt.Duplicate {status=http.StatusAccepted}
		writeJSON(w,status,json.RawMessage(encoded))
	}))
	defer origin.Close()
	var calls atomic.Int32
	nonces:=[]string{
		"e8f823b1-86ca-4eba-a7fe-8f66f3ff9831",
		"e8f823b1-86ca-4eba-a7fe-8f66f3ff9831",
		"e8f823b1-86ca-4eba-a7fe-8f66f3ff9832",
		"e8f823b1-86ca-4eba-a7fe-8f66f3ff9833",
	}
	if holdMode {for i:=range nonces {nonces[i]="d"+nonces[i][1:]}}
	// Nonces are globally unique across the two independent source tests.
	if provider=="chargebee" {
		nonces=append(nonces,"e8f823b1-86ca-4eba-a7fe-8f66f3ff9834")
		for i:=range nonces {nonces[i]="f"+nonces[i][1:]}
	}
	edge:=httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		if r.TLS==nil||!r.TLS.HandshakeComplete||r.Host!=bearerFixtureHost||
			r.Method!=http.MethodPost||r.URL.EscapedPath()!=path||r.URL.RawQuery!=""{
			http.Error(w,"edge rejected",401);return
		}
		body,err:=io.ReadAll(http.MaxBytesReader(w,r.Body,maxPayload))
		if err!=nil {http.Error(w,"invalid",400);return}
		out,err:=http.NewRequestWithContext(r.Context(),http.MethodPost,origin.URL+path,bytes.NewReader(body))
		if err!=nil {http.Error(w,"invalid",400);return}
		out.Host=bearerFixtureHost
		out.Header=r.Header.Clone()
		n:=int(calls.Add(1))-1
		if n>=len(nonces){http.Error(w,"unexpected request",400);return}
		signBearerFixtureNonce(out,body,key,time.Now().Unix(),sourceID,provider,nonces[n],profile)
		res,err:=origin.Client().Do(out)
		if err!=nil {http.Error(w,"origin unavailable",503);return}
		defer res.Body.Close()
		w.WriteHeader(res.StatusCode)
		_,_=io.Copy(w,res.Body)
	}))
	defer edge.Close()
	var receipt string
	statuses:=[]int{200,409,200,401}
	if holdMode {statuses[0]=202}
	if provider=="chargebee" {statuses=append(statuses,200)}
	for i,expected:=range statuses{
		bodyForRequest:=raw
		if i==4 {bodyForRequest=[]byte(`{"id":"ev_atomic_zero_fixture","event_type":"subscription_cancelled"}`)}
		req,err:=http.NewRequestWithContext(ctx,http.MethodPost,edge.URL+path,bytes.NewReader(bodyForRequest))
		if err!=nil {t.Fatal("synthetic request unavailable")}
		req.Host=bearerFixtureHost
		req.Header.Set("Content-Type","application/json")
		req.Header.Set(header,credential)
		if i==3 {req.Header.Set(header,"wrong-credential")}
		req.Header.Set(bearerEdgeProofHeader,"untrusted")
		res,err:=edge.Client().Do(req)
		if err!=nil {t.Fatal("synthetic TLS request failed")}
		body,err:=io.ReadAll(res.Body)
		res.Body.Close()
		if err!=nil||res.StatusCode!=expected {t.Fatalf("admission response status %d want %d",res.StatusCode,expected)}
		if expected!=200&&expected!=202 {continue}
		var got inboundResult
		routed:=1
		if i==4 {routed=0}
		if json.Unmarshal(body,&got)!=nil||!uuidPattern.MatchString(got.ID)||got.Routed!=routed||got.Duplicate!=(i==2){
			t.Fatal("invalid admission receipt")
		}
		if holdMode && (got.Status!="held_for_credits"||got.CreditHoldExpiresAt==nil) {t.Fatal("held receipt state unavailable")}
		if i==0 {receipt=got.ID}else if i==2&&got.ID!=receipt {t.Fatal("duplicate receipt changed")}else if i==4&&got.ID==receipt {t.Fatal("distinct zero-route receipt reused")}
	}
	if calls.Load()!=int32(len(statuses)) {t.Fatal("unexpected admission request count")}
}
