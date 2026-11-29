package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestSignedReceipt(t *testing.T) {
	m := fixture()
	p := m.Projects[0]
	now := time.Now()
	body := fmt.Sprintf(`{"id":"00000000-0000-0000-0000-000000000099","type":"fixture.soak","created_at":%q,"data":{"run":%q,"sequence":1}}`, now.Format(time.RFC3339Nano), m.Run)
	stamp := strconv.FormatInt(now.Unix(), 10)
	req := func(raw string) *http.Request {
		r := httptest.NewRequest(http.MethodPost, "/", strings.NewReader(raw))
		r.Header.Set("X-Webhook-Destination", p.Destination)
		r.Header.Set("X-Webhook-Id", "00000000-0000-0000-0000-000000000099")
		r.Header.Set("X-Webhook-Event", "fixture.soak")
		r.Header.Set("X-Webhook-Timestamp", stamp)
		mac := hmac.New(sha256.New, []byte("fixture-secret"))
		mac.Write([]byte(stamp + "." + body))
		r.Header.Set("X-Webhook-Signature", "v1="+hex.EncodeToString(mac.Sum(nil)))
		return r
	}
	if got, err := signedReceipt(req(body), p, "fixture-secret", m.Run, now); err != nil || got.seq != 1 {
		t.Fatalf("valid signature: %v", err)
	}
	if _, err := signedReceipt(req(body+" "), p, "fixture-secret", m.Run, now); err == nil {
		t.Fatal("tampered body passed")
	}
	if _, err := signedReceipt(req(body), p, "fixture-secret", m.Run, now.Add(6*time.Minute)); err == nil {
		t.Fatal("stale signature passed")
	}
}
func TestReceiverJournalExactCoverage(t *testing.T) {
	m := fixture()
	var lines []string
	for i, p := range m.Projects {
		for seq := int64(0); seq < p.Count; seq++ {
			lines = append(lines, fmt.Sprintf("%s\t%s\t%s\t%d\t00000000-0000-0000-0000-%012d", p.Project, p.Destination, m.Run, seq, 100+int64(i)*10+seq))
		}
	}
	header := strings.Join(receiverHeader, "\t") + "\n"
	check := func(rows []receipt) error { return nil }
	valid := header + strings.Join(lines, "\n") + "\n"
	if err := scanReceiverJournal(m, strings.NewReader(valid+lines[0]+"\n"), check); err != nil {
		t.Fatal(err)
	}
	if err := scanReceiverJournal(m, strings.NewReader(header+strings.Join(lines[1:], "\n")+"\n"+lines[1]+"\n"), check); err == nil {
		t.Fatal("duplicate hid missing event")
	}
	if err := scanReceiverJournal(m, strings.NewReader(strings.Replace(valid, m.Run, "foreign", 1)), check); err == nil {
		t.Fatal("foreign run passed")
	}
}
