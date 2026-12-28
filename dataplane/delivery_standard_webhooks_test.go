package main

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"io"
	"testing"
	"time"

	"github.com/quarj0/webhook-reliability-api/dataplane/sources"
)

func TestStandardWebhooksDjangoConfigAndDeliverySignature(t *testing.T) {
	const project = "11111111-1111-1111-1111-111111111111"
	const destination = "22222222-2222-2222-2222-222222222222"
	// Independent Python AES-GCM with key and nonce bytes in ascending order.
	const fixture = "000102030405060708090a0b3c20a369a9c7f83baf29e3ffc19a4242acb3ff559d0b331916048ae8321e65d0697fc1978ded32ba07c11c9fedf30a02ce7b17e529b3c0857ed66f5a5994a4a8b25ba5339080492d58159a21abf74fba7de2843730310a30babff5ad3f88cee9839061db866de838ed7559dc211b4620ca150ddf8ca64af66fc577eff1920f60df3372a2eba0ae31608e27ca4ef83131ab8d4cbf16d9251e693e821fadb241"
	data, err := hex.DecodeString(fixture)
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
	job := deliveryJob{id: "msg_fixture", destination: destination, config: data, eventType: "fixture.event", payload: json.RawMessage(`{"type":"fixture.event"}`)}
	target, err := resolver(job)
	if err != nil || target.signingProtocol != "standard_webhooks" {
		t.Fatalf("v3 config failed: %v", err)
	}
	if _, err := resolver(deliveryJob{destination: project, config: data}); err == nil {
		t.Fatal("wrong destination accepted")
	}
	wrong, _ := newProjectDeliveryResolver(destination, key)
	if _, err := wrong(job); err == nil {
		t.Fatal("wrong project accepted")
	}
	target.payloadContract = &deliveryPayloadContract{Format: "raw"}
	now := time.Unix(1766100000, 0)
	for i := range 2 {
		attempt := now.Add(time.Duration(i) * time.Second)
		req, err := signedDeliveryRequest(context.Background(), target, job, attempt)
		if err != nil {
			t.Fatal(err)
		}
		body, err := io.ReadAll(req.Body)
		if err != nil || string(body) != string(job.payload) || req.Header.Get("Webhook-Id") != job.id || req.Header.Get("X-Webhook-Signature") != "" {
			t.Fatalf("wrong delivery payload or headers: %v", err)
		}
		if err := sources.DefaultRegistry().Verify("standard_webhooks", string(target.secret), req.Header, body, attempt); err != nil {
			t.Fatalf("verification failed: %v", err)
		}
		if i == 0 && req.Header.Get("Webhook-Signature") != "v1,sey2ofFdmLY0wWhUrpEFTUwQMI58yoNW6upGxxHrhgY=" {
			t.Fatal("independent signature vector mismatch")
		}
	}
	target.secret = []byte("invalid")
	if _, err := signedDeliveryRequest(context.Background(), target, job, now); err == nil {
		t.Fatal("invalid signing secret used")
	}
}
