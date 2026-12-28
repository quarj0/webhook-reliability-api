package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/quarj0/webhook-reliability-api/dataplane/sources"
)

func TestProjectResolverReadsDjangoCiphertext(t *testing.T) {
	const project = "11111111-1111-1111-1111-111111111111"
	const destination = "22222222-2222-2222-2222-222222222222"
	// Created by Django's AES-GCM envelope using the test key and nonce below.
	data, err := hex.DecodeString("000102030405060708090a0b3c20a369a9c7f83baf29e3ffc19a4242acb3ff559d0b331916048ae8321e65d0697fc19790b57df311ca428be1ff5c4d9c3c42a17af4d0bf5ce54f6d3ad9d5cc9655be0ea6a3434c6f3dcd0086e169c54befaa1013177115b0cdae53c0e6a444b254a09ac604f155")
	if err != nil {
		t.Fatal(err)
	}
	key := make([]byte, 32)
	for i := range key {
		key[i] = byte(i)
	}
	resolver, err := newProjectDeliveryResolver(project, key)
	if err != nil {
		t.Fatal(err)
	}
	target, err := resolver(deliveryJob{destination: destination, config: data})
	if err != nil || target.url != "https://example.com/webhook?token=fixture" || string(target.secret) != "fixture-signing-secret" {
		t.Fatal("Django fixture decryption failed")
	}
	if _, err := resolver(deliveryJob{destination: project, config: data}); err == nil {
		t.Fatal("configuration authenticated for a different destination")
	}
}

func TestProjectWorkerDeliversSignedFanoutAndPreservesDeferredJobs(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	otherID := seedDelivery(t, ctx, store, other)
	digest := sha256.Sum256([]byte(tenant.key))
	accepted, _, err := store.accept(ctx, digest, acceptance{Deliveries: []delivery{
		{tenant.endpoints[0], "booking.confirmed", json.RawMessage(`{"sequence":1}`)},
		{tenant.endpoints[1], "booking.confirmed", json.RawMessage(`{"sequence":1}`)},
	}})
	if err != nil || len(accepted) != 2 {
		t.Fatalf("could not accept both deliveries: %v", err)
	}
	var key [32]byte
	key[0] = 1
	standardSecret := "whsec_" + base64.StdEncoding.EncodeToString(key[:])
	for _, item := range accepted {
		version := "v1"
		config := map[string]string{
			"url": "https://example.com/" + item.Endpoint, "secret": "fixture-key-" + item.Endpoint,
		}
		if item.Endpoint == accepted[1].Endpoint {
			version = "v3"
			config["secret"] = standardSecret
			config["signing_protocol"] = "standard_webhooks"
		}
		payload, err := json.Marshal(config)
		if err != nil {
			t.Fatal(err)
		}
		block, err := aes.NewCipher(key[:])
		if err != nil {
			t.Fatal(err)
		}
		aead, err := cipher.NewGCMWithRandomNonce(block)
		if err != nil {
			t.Fatal(err)
		}
		sealed := aead.Seal(nil, nil, payload, []byte("hookstride:go-destination:"+version+":"+tenant.project+":"+item.Endpoint))
		if _, err := pool.Exec(ctx, `
			INSERT INTO hookstride_data.destination_delivery (project_id, destination_id, config, expires_at)
			VALUES ($1::uuid, $2::uuid, $3, statement_timestamp() + interval '5 minutes')`, tenant.project, item.Endpoint, sealed); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.projects SET config_expires_at = now() + interval '5 minutes'
		WHERE id = $1::uuid`, tenant.project); err != nil {
		t.Fatal(err)
	}

	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		for _, item := range accepted {
			if r.URL.Path == "/"+item.Endpoint {
				if item.Endpoint == accepted[1].Endpoint {
					body, err := io.ReadAll(io.LimitReader(r.Body, 8192))
					if err != nil || r.Header.Get("Webhook-Id") != item.ID || r.Header.Get("X-Webhook-Signature") != "" ||
						sources.DefaultRegistry().Verify("standard_webhooks", standardSecret, r.Header, body, time.Now()) != nil {
						t.Error("worker failed Standard Webhooks receiver verification")
					}
				} else {
					verifyReceiverSignature(t, r, "fixture-key-"+item.Endpoint, item.ID, item.Endpoint)
				}
				w.WriteHeader(http.StatusNoContent)
				return
			}
		}
		t.Error("worker chose an unexpected destination")
		w.WriteHeader(http.StatusNotFound)
	}))
	defer receiver.Close()
	transport := receiver.Client().Transport.(*http.Transport).Clone()
	defer transport.CloseIdleConnections()
	transport.DialContext = func(ctx context.Context, network, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, receiver.Listener.Addr().String())
	}
	worker := deliveryWorker{
		store: store, target: deliveryTarget{scope: destinationScope{project: tenant.project}},
		client: &http.Client{Transport: transport},
	}
	worker.resolveTarget, err = newProjectDeliveryResolver(tenant.project, make([]byte, 32))
	if err != nil {
		t.Fatal(err)
	}
	runClaim(t, ctx, worker, true)
	runClaim(t, ctx, worker, true)
	var deferred int
	if err := pool.QueryRow(ctx, `
		SELECT count(*) FROM hookstride_data.delivery_outbox
		WHERE scope_project=$1::uuid AND completed_attempts=0 AND lease_token IS NULL AND available_at > now()
	`, tenant.project).Scan(&deferred); err != nil || deferred != 2 {
		t.Fatalf("deferred jobs consumed their retry budget or lost their queue entry: %d, %v", deferred, err)
	}
	worker.resolveTarget, err = newProjectDeliveryResolver(tenant.project, key[:])
	if err != nil {
		t.Fatal(err)
	}
	for _, item := range accepted {
		makeDue(t, ctx, pool, item.ID)
	}
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.destination_delivery SET expires_at=now()-interval '1 second'
		WHERE project_id=$1::uuid AND destination_id=$2::uuid`, tenant.project, accepted[1].Endpoint); err != nil {
		t.Fatal(err)
	}
	runClaim(t, ctx, worker, true)
	runClaim(t, ctx, worker, false)
	checkAttempt(t, ctx, pool, accepted[0].ID, 1, http.StatusNoContent, "delivered", "delivered")
	waitForStatus(t, ctx, pool, accepted[1].ID, "pending")
	waitForStatus(t, ctx, pool, otherID, "pending")
	synthetic := deliveryWorker{
		store: store, target: deliveryTarget{scope: destinationScope{tenant.project, accepted[1].Endpoint}},
	}
	runClaim(t, ctx, synthetic, false)
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.destination_delivery SET expires_at=now()+interval '5 minutes'
		WHERE project_id=$1::uuid AND destination_id=$2::uuid`, tenant.project, accepted[1].Endpoint); err != nil {
		t.Fatal(err)
	}
	runClaim(t, ctx, worker, true)
	runClaim(t, ctx, worker, false)
	checkAttempt(t, ctx, pool, accepted[1].ID, 1, http.StatusNoContent, "delivered", "delivered")
}

func TestStagingIdleDeliveryScope(t *testing.T) {
	projects, err := stagingDeliveryProjects("", "", true)
	if err != nil || len(projects) != 0 {
		t.Fatal("idle scope must contain no projects")
	}
	if _, err := stagingDeliveryProjects("", "", false); err == nil {
		t.Fatal("strict worker accepted empty scope")
	}
	if _, err := stagingDeliveryProjects("invalid", "", true); err == nil {
		t.Fatal("idle mode accepted invalid project scope")
	}
	const project = "11111111-1111-1111-1111-111111111111"
	projects, err = stagingDeliveryProjects(project, "", true)
	if err != nil || len(projects) != 1 || projects[0] != project {
		t.Fatal("idle mode changed explicit project scope")
	}
}
