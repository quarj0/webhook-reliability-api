package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
)

func TestManagedDeliveryProjectList(t *testing.T) {
	const first = "11111111-1111-1111-1111-111111111111"
	const second = "22222222-2222-2222-2222-222222222222"
	if projects, err := managedDeliveryProjects(first, ""); err != nil || !slices.Equal(projects, []string{first}) {
		t.Fatalf("single project: %v, %v", projects, err)
	}
	if projects, err := managedDeliveryProjects("", first+", "+second); err != nil || !slices.Equal(projects, []string{first, second}) {
		t.Fatalf("multi-project list: %v, %v", projects, err)
	}
	for _, value := range []string{"invalid", first + "," + first, strings.Repeat(first+",", 200) + second} {
		if _, err := managedDeliveryProjects(first, value); err == nil {
			t.Fatal("invalid managed project list accepted")
		}
	}
}

func TestDeliveryScheduleRotatesAcrossReadyProjects(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	first, second, paused, foreign := seedTenant(t, ctx, pool, 10), seedTenant(t, ctx, pool, 10),
		seedTenant(t, ctx, pool, 10), seedTenant(t, ctx, pool, 10)
	all := []testTenant{first, second, paused, foreign}
	firstID, secondID := seedDelivery(t, ctx, store, first), seedDelivery(t, ctx, store, second)
	otherFirstID := seedDelivery(t, ctx, store, first)
	pausedID, foreignID := seedDelivery(t, ctx, store, paused), seedDelivery(t, ctx, store, foreign)
	key := make([]byte, 32)
	block, err := aes.NewCipher(key)
	if err != nil {
		t.Fatal(err)
	}
	ciphertext, err := cipher.NewGCMWithRandomNonce(block)
	if err != nil {
		t.Fatal(err)
	}
	for _, tenant := range all {
		destination := tenant.endpoints[0]
		raw, err := json.Marshal(map[string]string{
			"url": "https://example.com/" + destination, "secret": "fixture-" + destination,
		})
		if err != nil {
			t.Fatal(err)
		}
		sealed := ciphertext.Seal(nil, nil, raw, []byte("hookstride:go-destination:v1:"+tenant.project+":"+destination))
		if _, err := pool.Exec(ctx, `
			INSERT INTO hookstride_data.destination_delivery (project_id, destination_id, config, expires_at)
			VALUES ($1::uuid, $2::uuid, $3, statement_timestamp() + interval '5 minutes')`, tenant.project, destination, sealed); err != nil {
			t.Fatal(err)
		}
		if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at = now() + interval '5 minutes', active = $2 WHERE id = $1::uuid", tenant.project, tenant.project != paused.project); err != nil {
			t.Fatal(err)
		}
	}
	projects := []string{first.project, second.project, paused.project}
	ready, err := store.readyDeliveryProjects(ctx, projects)
	if err != nil || len(ready) != 2 || !ready[first.project] || !ready[second.project] {
		t.Fatalf("readiness crossed project scope: %+v, %v", ready, err)
	}

	deliveries := make(chan string, 3)
	expected := map[string]string{
		firstID: first.endpoints[0], otherFirstID: first.endpoints[0], secondID: second.endpoints[0],
	}
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		destination := strings.TrimPrefix(r.URL.Path, "/")
		deliveries <- destination
		eventID := r.Header.Get("X-Webhook-Id")
		if expected[eventID] != destination {
			t.Error("receiver saw an event outside its authorized project")
		}
		verifyReceiverSignature(t, r, "fixture-"+destination, eventID, destination)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	client := receiver.Client()
	transport := client.Transport.(*http.Transport)
	transport.DialContext = func(ctx context.Context, network, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, receiver.Listener.Addr().String())
	}
	schedule := deliverySchedule{ready: make([]bool, len(projects))}
	for _, project := range projects {
		resolver, err := newProjectDeliveryResolver(project, key)
		if err != nil {
			t.Fatal(err)
		}
		schedule.workers = append(schedule.workers, deliveryWorker{
			store: store, target: deliveryTarget{scope: destinationScope{project: project}},
			client: client, resolveTarget: resolver,
		})
	}
	schedule.replaceReady(ready)
	for _, destination := range []string{first.endpoints[0], second.endpoints[0], first.endpoints[0]} {
		worked, err := schedule.runNext(ctx)
		if err != nil || !worked {
			t.Fatalf("scheduled delivery: %v", err)
		}
		select {
		case got := <-deliveries:
			if got != destination {
				t.Fatalf("wrong destination order: got %s, want %s", got, destination)
			}
		default:
			t.Fatal("scheduled delivery did not reach the receiver")
		}
	}
	waitForStatus(t, ctx, pool, firstID, "delivered")
	waitForStatus(t, ctx, pool, secondID, "delivered")
	waitForStatus(t, ctx, pool, pausedID, "pending")
	waitForStatus(t, ctx, pool, foreignID, "pending")
}
