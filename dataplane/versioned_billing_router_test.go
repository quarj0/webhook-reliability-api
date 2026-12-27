package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

type billingFixtureClassifier struct {
	mode string
	err  error
}

func (f billingFixtureClassifier) key(context.Context, [32]byte) (string, error) {
	return f.mode, f.err
}
func (f billingFixtureClassifier) project(context.Context, string) (string, error) {
	return f.mode, f.err
}
func (f billingFixtureClassifier) source(context.Context, string, string) (string, error) {
	return f.mode, f.err
}

type billingFixtureStore struct {
	ingressStore
	outbound, inbound, batch int
	failure                  error
}

func (s *billingFixtureStore) accept(context.Context, [32]byte, acceptance) ([]event, bool, error) {
	s.outbound++
	return nil, false, s.failure
}
func (s *billingFixtureStore) acceptInbound(context.Context, inboundSource, inboundMessage) (inboundResult, error) {
	s.inbound++
	return inboundResult{}, s.failure
}
func (s *billingFixtureStore) acceptInboundBatch(context.Context, inboundSource, []inboundMessage) ([]inboundResult, error) {
	s.batch++
	return nil, s.failure
}

func TestMixedBillingIntakeNoLegacyRetry(t *testing.T) {
	ctx := context.Background()
	legacy := &billingFixtureStore{}
	versioned := &billingFixtureStore{failure: errors.New("exhausted")}
	mixed := mixedBillingIntake{
		ingressStore: legacy, legacyInbound: legacy,
		versioned: versioned, versionedInbound: versioned,
		router: billingFixtureClassifier{mode: billingModeVersioned},
	}
	_, _, err := mixed.accept(ctx, [32]byte{}, acceptance{})
	if err == nil || versioned.outbound != 1 || legacy.outbound != 0 {
		t.Fatal("versioned rejection fell back or retried")
	}
	src := inboundSource{billingRouteMode: billingModeVersioned}
	if _, err := mixed.acceptInbound(ctx, src, inboundMessage{}); err == nil || versioned.inbound != 1 || legacy.inbound != 0 {
		t.Fatal("versioned inbound rejection fell back or retried")
	}
	if _, err := mixed.acceptInboundBatch(ctx, src, []inboundMessage{{}}); err == nil || versioned.batch != 1 || legacy.batch != 0 {
		t.Fatal("versioned batch rejection fell back or retried")
	}
	mixed.router = billingFixtureClassifier{mode: billingModeLegacy}
	if _, err := mixed.acceptInbound(ctx, src, inboundMessage{}); err == nil || legacy.inbound != 0 {
		t.Fatal("accepted a versioned snapshot against a changed legacy route")
	}
	src.billingRouteMode = billingModeLegacy
	if _, err := mixed.acceptInbound(ctx, src, inboundMessage{}); err != nil || legacy.inbound != 1 {
		t.Fatal("existing legacy inbound no longer works")
	}
	if _, _, err := mixed.accept(ctx, [32]byte{}, acceptance{}); err != nil || legacy.outbound != 1 {
		t.Fatal("existing legacy outbound no longer works")
	}
	mixed.router = billingFixtureClassifier{err: errors.New("unavailable")}
	if _, _, err := mixed.accept(ctx, [32]byte{}, acceptance{}); err == nil || legacy.outbound != 1 || versioned.outbound != 1 {
		t.Fatal("classifier outage fell back to an intake writer")
	}
}

func TestMixedBillingRouterRestrictedHTTPS(t *testing.T) {
	routerDSN := os.Getenv("HOOKSTRIDE_BILLING_ROUTER_TEST_DSN")
	outboundDSN := os.Getenv("HOOKSTRIDE_BILLING_ROUTER_OUTBOUND_DSN")
	inboundDSN := os.Getenv("HOOKSTRIDE_BILLING_ROUTER_INBOUND_DSN")
	baseDSN := os.Getenv("HOOKSTRIDE_BILLING_ROUTER_BASE_DSN")
	ca:=os.Getenv("HOOKSTRIDE_BILLING_ROUTER_TEST_CA")
	wrongCA:=os.Getenv("HOOKSTRIDE_BILLING_ROUTER_TEST_WRONG_CA")
	destination := os.Getenv("HOOKSTRIDE_BILLING_ROUTER_TEST_DESTINATION")
	target := os.Getenv("HOOKSTRIDE_BILLING_ROUTER_TEST_TARGET")
	if routerDSN == "" {
		t.Skip("requires disposable restricted router and writer")
	}
	if os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" || !uuidPattern.MatchString(destination) || !uuidPattern.MatchString(target) {
		t.Fatal("requires exact isolated role proof")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	open := func(dsn, user string) *pgxpool.Pool {
		t.Helper()
		cfg, err := pgxpool.ParseConfig(dsn)
		if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
			cfg.ConnConfig.User != user || !strings.HasPrefix(cfg.ConnConfig.Database, "test_hookstride_ci") {
			t.Fatal("requires exact restricted login")
		}
		db, err := pgxpool.NewWithConfig(ctx, cfg)
		if err != nil {
			t.Fatal("restricted billing connection unavailable")
		}
		return db
	}
	router := open(routerDSN, "event_plan_router_fixture")
	defer router.Close()
	writer := open(outboundDSN, "event_plan_outbound_fixture")
	defer writer.Close()
	heartbeat := "SELECT hookstride_data.versioned_billing_role_heartbeat($1,$2::uuid,$3)"
	if _, err := writer.Exec(ctx, heartbeat, "inbound", target, strings.Repeat("b",64)); err == nil {
		t.Fatal("writer refreshed unrelated inbound role")
	}
	if _, err := writer.Exec(ctx, heartbeat, "outbound", target, strings.Repeat("f",64)); err == nil {
		t.Fatal("writer refreshed wrong manifest")
	}
	if _, err := writer.Exec(ctx, heartbeat, "outbound", target, strings.Repeat("b",64)); err != nil {
		t.Fatal("actual outbound runtime heartbeat failed")
	}
	base := open(baseDSN,"billing_base_fixture")
	defer base.Close()
	config := billingRuntimeConfig{
		routerDSN: routerDSN,outboundDSN: outboundDSN,inboundDSN: inboundDSN,
		target: target,manifest: strings.Repeat("b",64),
	}
	collision := config
	collision.inboundDSN = outboundDSN
	if bad,err:=openCommissionedBillingRuntime(ctx,base,collision); err==nil {
		bad.Close()
		t.Fatal("same restricted role accepted for two runtime authorities")
	}
	if ca=="" || wrongCA=="" { t.Fatal("actual PostgreSQL TLS roots required") }
	changeDSN:=func(name,value string) string {
		t.Helper()
		u,err:=url.Parse(outboundDSN)
		if err!=nil { t.Fatal("invalid disposable connection URL") }
		q:=u.Query()
		q.Set(name,value)
		u.RawQuery=q.Encode()
		return u.String()
	}
	for label, value := range map[string]string{
		"disable":changeDSN("sslmode","disable"),
		"prefer":changeDSN("sslmode","prefer"),
		"wrong CA":changeDSN("sslrootcert",wrongCA),
		"multi-host":strings.Replace(outboundDSN,"@127.0.0.1:","@127.0.0.1,127.0.0.2:",1),
		"ambient role":changeDSN("options","-c role=event_plan_inbound_fixture"),
	} {
		if value==outboundDSN { t.Fatalf("missing actual %s fixture substitution",label) }
		wrong:=config
		wrong.outboundDSN=value
		if bad,err:=openCommissionedBillingRuntime(ctx,base,wrong); err==nil {
			bad.Close()
			t.Fatalf("weak %s role connection accepted",label)
		}
	}
	runtime,err:=openCommissionedBillingRuntime(ctx,base,config)
	if err!=nil || runtime.ready()!=nil {
		t.Fatal("actual three-role same-DB normal runtime did not become ready")
	}
	defer runtime.Close()
	legacy := &billingFixtureStore{failure: errors.New("legacy must not be used")}
	mixed := mixedBillingIntake{
		ingressStore: legacy, legacyInbound: legacy,
		versioned: eventPlanOutboundStore{postgresStore{db: runtime.outbound}},
		versionedInbound: eventPlanInboundStore{db: runtime.inbound},
		router: postgresBillingRouteClassifier{db: runtime.router},
	}
	server := httptest.NewTLSServer((api{writes: mixed, publicV2API: true}).routes())
	defer server.Close()
	payload := `{"n":` + strings.Repeat(" ", 65537-7) + "1}"
	body := fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture.router","payload":%s}`, destination, payload)
	send := func(token string, expected int) string {
		t.Helper()
		req, err := http.NewRequestWithContext(ctx,http.MethodPost,server.URL+"/api/v2/events/",strings.NewReader(body))
		if err != nil {
			t.Fatal("invalid synthetic request")
		}
		req.Header.Set("Authorization","Bearer "+token)
		req.Header.Set("Content-Type","application/json")
		req.Header.Set("Idempotency-Key","router-stable")
		response, err := server.Client().Do(req)
		if err != nil {
			t.Fatal("isolated HTTPS unavailable")
		}
		defer response.Body.Close()
		data, err := io.ReadAll(io.LimitReader(response.Body,1<<20))
		if err != nil || response.StatusCode != expected {
			t.Fatalf("mixed billing router expected %d got %d",expected,response.StatusCode)
		}
		if expected == 401 {
			return ""
		}
		var receipt event
		if json.Unmarshal(data,&receipt) != nil || !uuidPattern.MatchString(receipt.ID) {
			t.Fatal("invalid synthetic funded receipt")
		}
		return receipt.ID
	}
	send("whrk_wrong_router_key",401)
	first := send("whrk_synthetic_router_key",201)
	if send("whrk_synthetic_router_key",200) != first || legacy.outbound != 0 {
		t.Fatal("mixed runtime changed duplicate or fell back")
	}
}
