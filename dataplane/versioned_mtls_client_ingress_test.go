package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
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

func TestActualVersionedInboundMTLS(t *testing.T) {
	writerDSN, readerDSN, ownerDSN := os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_WRITER_DSN"),
		os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_READER_DSN"), os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_OWNER_DSN")
	if writerDSN == "" || readerDSN == "" || ownerDSN == "" {
		t.Skip("requires disposable versioned client mTLS fixture")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 35*time.Second)
	defer cancel()
	wcfg, e1 := pgxpool.ParseConfig(writerDSN)
	rcfg, e2 := pgxpool.ParseConfig(readerDSN)
	ocfg, e3 := pgxpool.ParseConfig(ownerDSN)
	if e1 != nil || e2 != nil || e3 != nil || os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" ||
		wcfg.ConnConfig.Host != "127.0.0.1" || wcfg.ConnConfig.Database != "test_hookstride_source_test" ||
		wcfg.ConnConfig.User != "versioned_mtls_client_writer_fixture" ||
		rcfg.ConnConfig.User != "versioned_mtls_client_listener_fixture" ||
		rcfg.ConnConfig.Host != wcfg.ConnConfig.Host || rcfg.ConnConfig.Port != wcfg.ConnConfig.Port ||
		rcfg.ConnConfig.Database != wcfg.ConnConfig.Database ||
		ocfg.ConnConfig.Host != wcfg.ConnConfig.Host || ocfg.ConnConfig.Port != wcfg.ConnConfig.Port ||
		ocfg.ConnConfig.Database != wcfg.ConnConfig.Database {
		t.Fatal("requires exact disposable mTLS role fixture")
	}
	w, err := pgxpool.NewWithConfig(ctx, wcfg)
	if err != nil { t.Fatal("temporary writer unavailable") }
	defer w.Close()
	r, err := pgxpool.NewWithConfig(ctx, rcfg)
	if err != nil { t.Fatal("temporary listener unavailable") }
	defer r.Close()
	owner, err := pgxpool.NewWithConfig(ctx, ocfg)
	if err != nil { t.Fatal("temporary owner unavailable") }
	defer owner.Close()
	if selected, err := useVersionedMTLSListener(ctx, w, r); err != nil || !selected {
		t.Fatal("actual distinct versioned roles not recognized")
	}
	writer, reader, err := openVersionedMTLSListenerPools(ctx, writerDSN, readerDSN, w, r)
	if err != nil { t.Fatal("exact verified physical versioned listener boundary unavailable") }
	defer writer.Close()
	defer reader.Close()
	intake := versionedMTLSOutboundStore{eventPlanOutboundStore{postgresStore{writer}}}
	listener := versionedMTLSListenerStore{reader}
	token := os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_CLIENT_TOKEN")
	project, destination, secondDestination, credential := os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_PROJECT"),
		os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_DESTINATION"), os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_SECOND_DESTINATION"),
		os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_CREDENTIAL")
	for _, id := range []string{project,destination,secondDestination,credential} {
		if !uuidPattern.MatchString(id) { t.Fatal("fixture scope unavailable") }
	}
	if !strings.HasPrefix(token,"whmtls_") || len(token)!=len("whmtls_")+64 {
		t.Fatal("fixture token unavailable")
	}
	caRaw, err := os.ReadFile(os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_CLIENT_CA"))
	if err != nil { t.Fatal("fixture client CA unavailable") }
	clientRoots, err := inboundMTLSClientRoots(caRaw,time.Now())
	if err != nil { t.Fatal("fixture client CA invalid") }
	pair,err:=tls.LoadX509KeyPair(os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_CLIENT_CERT"),os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_CLIENT_KEY"))
	if err!=nil { t.Fatal("fixture client identity unavailable") }
	wrong,err:=tls.LoadX509KeyPair(os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_WRONG_CERT"),os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_WRONG_KEY"))
	if err!=nil { t.Fatal("fixture wrong client identity unavailable") }
	leafDigest:=sha256.Sum256(pair.Certificate[0])
	external:=sha256.Sum256([]byte(token))
	serverCA, signer:=inboundTestCA(t)
	serverPair:=inboundTestLeaf(t,serverCA,signer,true,2)
	serverTLS,err:=inboundMTLSTLSConfig(inboundFixtureHost,serverPair,clientRoots)
	if err!=nil { t.Fatal("fixture TLS server configuration unavailable") }
	trust:=x509.NewCertPool()
	trust.AddCert(serverCA)
	edgePublic,edgeSigner,edgeErr:=ed25519.GenerateKey(rand.Reader)
	if edgeErr!=nil {t.Fatal("fixture edge identity unavailable")}
	instance:=hex.EncodeToString(edgePublic)
	var revoke atomic.Bool
	handler:=inboundMTLSGate(inboundFixtureHost,func(check context.Context,cert,key [32]byte)(boundMTLSIdentity,error){
		identity,err:=listener.lookup(check,cert,key)
		if err==nil && revoke.CompareAndSwap(true,false) {
			tag,mutationErr:=owner.Exec(check,"UPDATE public.destinations_inboundmtlscredential SET revoked_at=clock_timestamp() WHERE id=$1::uuid AND revoked_at IS NULL",credential)
			if mutationErr!=nil || tag.RowsAffected()!=1 {
				return boundMTLSIdentity{},errors.New("fixture revoke unavailable")
			}
		}
		return identity,err
	},mtlsEdgeWitness(instance,(api{publicV2API:true,writes:intake,admission:versionedMTLSAdmission(intake)}).routes()))
	server:=httptest.NewUnstartedServer(handler)
	server.TLS=serverTLS
	server.StartTLS()
	defer server.Close()
	newClient:=func(certs ...tls.Certificate)*http.Client{
		tr:=&http.Transport{TLSClientConfig:&tls.Config{RootCAs:trust,ServerName:inboundFixtureHost,Certificates:certs,MinVersion:tls.VersionTLS12}}
		t.Cleanup(tr.CloseIdleConnections)
		return &http.Client{Transport:tr,Timeout:4*time.Second}
	}
	valid:=newClient(pair)
	single:=[]byte(`{"endpoint":"`+destination+`","event_type":"fixture.mtls","payload":{ }}`)
	fanout:=[]byte(`{"deliveries":[{"endpoint":"`+destination+`","event_type":"fixture.fanout","payload":1},{"endpoint":"`+secondDestination+`","event_type":"fixture.fanout","payload":2}]}`)
	send:=func(c *http.Client,path,key,idem string,body []byte,want int)[]byte{
		t.Helper()
		req,err:=http.NewRequest(http.MethodPost,server.URL+path,bytes.NewReader(body))
		if err!=nil{t.Fatal(err)}
		req.Host=inboundFixtureHost
		req.Header.Set("Authorization","Bearer "+key)
		req.Header.Set("Content-Type","application/json")
		req.Header.Set("Idempotency-Key",idem)
		resp,err:=c.Do(req)
		if want==0{
			if err==nil { resp.Body.Close();t.Fatal("missing certificate passed TLS") }
			return nil
		}
		if err!=nil{t.Fatal("fixture HTTPS request failed")}
		defer resp.Body.Close()
		raw,err:=io.ReadAll(io.LimitReader(resp.Body,1<<20))
		if err!=nil || resp.StatusCode!=want {
			t.Fatalf("fixture HTTPS status %d, expected %d",resp.StatusCode,want)
		}
		if (want==201 || want==200) && resp.Header.Get("X-Hookstride-MTLS-Edge-Instance")!=instance {
			t.Fatal("missing actual verified listener witness")
		}
		return raw
	}
	var command mtlsReadinessCommandV2
	if json.Unmarshal([]byte(os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_READINESS_SCOPE")),&command)!=nil {t.Fatal("typed source readiness missing")}
	command.IssuedAt=time.Now().Unix();command.ExpiresAt=command.IssuedAt+15
	command.RequestID="10000000-0000-4000-8000-000000000001"
	verify,commandSigner,_:=ed25519.GenerateKey(rand.Reader)
	observe:=versionedMTLSReadinessHandler(hex.EncodeToString(edgePublic),verify,edgeSigner,versionedMTLSReadinessStore{reader,writer}.resolve)
	checkReadiness:=func(cmd mtlsReadinessCommandV2,want bool){
	 body,_:=json.Marshal(cmd)
	 request:=httptest.NewRequest(http.MethodPost,"http://"+mtlsReadinessHost+mtlsReadinessPathV2,bytes.NewReader(body))
	 request.Header.Set("Content-Type","application/json")
	 request.Header.Set("X-Hookstride-MTLS-Readiness-Signature",base64.RawURLEncoding.EncodeToString(ed25519.Sign(commandSigner,append([]byte(mtlsReadinessDomainV2),body...))))
	 result:=httptest.NewRecorder();observe.ServeHTTP(result,request)
	 var receipt mtlsReadinessReceipt
	 signature,_:=base64.RawURLEncoding.DecodeString(result.Header().Get("X-Hookstride-MTLS-Readiness-Receipt-Signature"))
	 digest:=sha256.Sum256(body)
	 if result.Code!=200 || json.Unmarshal(result.Body.Bytes(),&receipt)!=nil || receipt.Ready!=want ||
	 !ed25519.Verify(edgePublic,append(append([]byte(mtlsReadinessReceiptDomainV2),digest[:]...),result.Body.Bytes()...),signature) {t.Fatal("typed signed readiness differs")}
	 if len(receipt.Credentials)!=1 || receipt.Credentials[0].Projected!=want {t.Fatal("typed credential scope differs")}
	}
	checkReadiness(command,true)
	badCommand:=command;badCommand.AuthoritySHA256=strings.Repeat("0",64);checkReadiness(badCommand,false)
	var nonceCount int
	if err:=owner.QueryRow(ctx,"SELECT count(*) FROM hookstride_data.versioned_mtls_listener_receipt").Scan(&nonceCount);err!=nil || nonceCount!=0 {t.Fatal("non-event readiness created listener proof")}
	first:=send(valid,"/api/v2/events/",token,"stable-client",single,http.StatusCreated)
	again:=send(valid,"/api/v2/events/",token,"stable-client",single,http.StatusOK)
    runtime:=versionedMTLSRuntimeReadinessHandler(instance,verify,edgeSigner,versionedMTLSReadinessStore{reader,writer}.runtime)
    runtimeCommand:=versionedMTLSRuntimeCommand{
        Contract:versionedMTLSRuntimeContract,Instance:instance,Target:command.Target,
        Manifest:command.Manifest,RequestID:"10000000-0000-4000-8000-000000000002",
        IssuedAt:time.Now().Unix(),ExpiresAt:time.Now().Unix()+15,
    }
    runtimeCommand.ExpiresAt=runtimeCommand.IssuedAt+15
    verifyRuntime:=func(cmd versionedMTLSRuntimeCommand,want int) {
        body,_:=json.Marshal(cmd)
        privateRequest:=httptest.NewRequest(http.MethodPost,"http://"+mtlsReadinessHost+versionedMTLSRuntimePath,bytes.NewReader(body))
        privateRequest.Header.Set("Content-Type","application/json")
        signed:=ed25519.Sign(commandSigner,append([]byte(versionedMTLSRuntimeDomain),body...))
        privateRequest.Header.Set("X-Hookstride-MTLS-Readiness-Signature",base64.RawURLEncoding.EncodeToString(signed))
        reply:=httptest.NewRecorder();runtime.ServeHTTP(reply,privateRequest)
        if reply.Code!=want {t.Fatalf("runtime readiness status %d, expected %d",reply.Code,want)}
        if want!=http.StatusOK {return}
        proof,_:=base64.RawURLEncoding.DecodeString(reply.Header().Get("X-Hookstride-MTLS-Readiness-Receipt-Signature"))
        digest:=sha256.Sum256(body)
        var receipt versionedMTLSRuntimeReceipt
        if json.Unmarshal(reply.Body.Bytes(),&receipt)!=nil || receipt.Instance!=instance ||
            receipt.Target!=cmd.Target || receipt.Manifest!=cmd.Manifest || receipt.RequestID!=cmd.RequestID ||
            !ed25519.Verify(edgePublic,append(append([]byte(versionedMTLSRuntimeReceiptDomain),digest[:]...),reply.Body.Bytes()...),proof) {
            t.Fatal("runtime signed readiness differs")
        }
        // Exact same public TLS-authenticated process instance above; only
        // synthetic scope metadata and public signature leave this fixture.
        summary,_:=json.Marshal(map[string]string{"command":base64.StdEncoding.EncodeToString(body),
            "receipt":base64.StdEncoding.EncodeToString(reply.Body.Bytes()),"proof":base64.StdEncoding.EncodeToString(proof)})
        t.Log("MTLS_RUNTIME_RECEIPT_JSON:"+string(summary))
    }
    verifyRuntime(runtimeCommand,http.StatusOK)
    stale:=runtimeCommand;stale.Instance=strings.Repeat("0",64);verifyRuntime(stale,http.StatusUnauthorized)
    foreign:=runtimeCommand;foreign.Target="10000000-0000-4000-8000-000000000003";verifyRuntime(foreign,http.StatusServiceUnavailable)

	var a,b struct{ID string `json:"id"`}
	if json.Unmarshal(first,&a)!=nil || json.Unmarshal(again,&b)!=nil || !uuidPattern.MatchString(a.ID) || a.ID!=b.ID{
		t.Fatal("actual mTLS idempotency receipt differs")
	}
	send(valid,"/api/v2/events/fanout/",token,"stable-fanout",fanout,http.StatusCreated)
	send(newClient(wrong),"/api/v2/events/",token,"wrong-leaf",single,http.StatusUnauthorized)
	send(newClient(),"/api/v2/events/",token,"no-leaf",single,0)
	send(valid,"/api/v1/events/",token,"legacy-path",single,http.StatusNotFound)
	// The listener's opaque receipt is one-use even for an ordinary duplicate.
	identity,err:=listener.lookup(ctx,leafDigest,external)
	if err!=nil{t.Fatal("actual listener handoff proof unavailable")}
	canonical:=`[{"endpoint":"`+destination+`","event_type":"fixture.mtls","payload":{}}]`
	raw,_:=json.Marshal(map[string]string{destination:"{ }"})
	query:=`SELECT duplicate FROM hookstride_data.versioned_mtls_accept_outbound(
		$1,$2,$3,$4,$5::uuid,$6::uuid,$7,$8::uuid,$9,$10,$11,$12::jsonb,false)`
	args:=[]any{identity.proof[:],identity.external[:],identity.certificate[:],identity.internal[:],
		identity.workspace,identity.project,identity.environment,identity.generation,destination,"stable-client",canonical,raw}
	var duplicate bool
	if err:=writer.QueryRow(ctx,query,args...).Scan(&duplicate);err!=nil || !duplicate {
		t.Fatal("actual duplicate listener receipt not reconciled")
	}
	if err:=writer.QueryRow(ctx,query,args...).Scan(&duplicate);err==nil {
		t.Fatal("writer reused consumed listener receipt")
	} else {var pe *pgconn.PgError;if !errors.As(err,&pe)||pe.Code!="HS401"{t.Fatal("wrong reused-receipt denial")}}
	var count int
	if err:=owner.QueryRow(ctx,"SELECT count(*) FROM hookstride_data.api_keys WHERE digest=$1",identity.internal[:]).Scan(&count);err!=nil || count!=0 {
		t.Fatal("versioned mTLS created an ordinary API key")
	}
	if err:=writer.QueryRow(ctx,"SELECT count(*) FROM hookstride_data.lookup_versioned_mtls_binding($1,$2)",external[:],leafDigest[:]).Scan(&count);err==nil {
		t.Fatal("writer could manufacture listener proof")
	}
	var plain=httptest.NewRequest(http.MethodPost,"http://"+inboundFixtureHost+"/api/v2/events/",nil)
	plain.Header.Set("Authorization","Bearer "+token)
	plain.Header.Set("X-Client-Cert","spoof")
	recorder:=httptest.NewRecorder()
	handler.ServeHTTP(recorder,plain)
	if recorder.Code!=401{t.Fatal("plaintext certificate assertion accepted")}
	revoke.Store(true)
	send(valid,"/api/v2/events/",token,"late-revoke",single,http.StatusUnauthorized)
	if revoke.Load(){t.Fatal("fixture never reached authenticated lookup before revoke")}
	send(valid,"/api/v2/events/",token,"after-revoke",single,http.StatusUnauthorized)
}
