package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"sync"
	"time"
)

// Disposable single-ingress listeners. No historical reads or durable
// payload copies. A restart expires the listener instead of silently resuming.
type previewHub struct {
	mu        sync.Mutex
	listeners map[string]*previewListener
	bytes     int
}
type previewListener struct {
	project, source        string
	created, expires, idle time.Time
	queue                  []*previewItem
	acked                  map[string]bool
	stopped                string
}
type previewItem struct {
	ID      string          `json:"-"`
	Event   json.RawMessage `json:"event"`
	Attempt int             `json:"attempt"`
	next    time.Time
}
type previewRequest struct {
	Project, Source, Session, Action, Message string
	Issued, Expires                           int64
}

func (h *previewHub) clear(l *previewListener) {
	for _, item := range l.queue {
		h.bytes -= len(item.Event)
	}
	l.queue = nil
}

func (h *previewHub) expire(now time.Time) {
	for id, l := range h.listeners {
		if !now.Before(l.idle) || !now.Before(l.expires) {
			h.clear(l)
			delete(h.listeners, id)
		}
	}
}

func (h *previewHub) offer(src inboundSource, m inboundMessage, r inboundResult, start time.Time) {
	if h == nil || r.Duplicate || r.ID == "" {
		return
	}
	now := time.Now().UTC()
	h.mu.Lock()
	defer h.mu.Unlock()
	for _, l := range h.listeners {
		if l.project != src.Project || l.source != src.ID || l.stopped != "" || !now.Before(l.expires) || !now.Before(l.idle) || start.Before(l.created) {
			continue
		}
		var body json.RawMessage = bytes.TrimSpace(m.Body)
		if len(body) == 0 || body[0] != '{' {
			body, _ = json.Marshal(map[string]json.RawMessage{"payload": body})
		}
		data, err := json.Marshal(map[string]any{"id": r.ID, "source_id": src.ID, "type": m.Type, "received_at": now, "data": body})
		if err != nil || len(data) > 65536 || len(body) == 0 {
			l.stopped = "payload_too_large"
		} else if len(l.queue) >= 256 || h.bytes+len(data) > 32<<20 {
			l.stopped = "queue_full"
		}
		if l.stopped != "" {
			h.clear(l)
			continue
		}
		h.bytes += len(data)
		l.queue = append(l.queue, &previewItem{ID: r.ID, Event: data})
	}
}

func (h *previewHub) command(c previewRequest, now time.Time) (int, any) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.expire(now)
	l := h.listeners[c.Session]
	if c.Action == "start" && l == nil {
		if len(h.listeners) >= 256 {
			return 429, nil
		}
		if h.listeners == nil {
			h.listeners = make(map[string]*previewListener)
		}
		l = &previewListener{project: c.Project, source: c.Source, created: now, expires: time.Unix(c.Expires, 0), acked: make(map[string]bool)}
		h.listeners[c.Session] = l
	}
	if l == nil || l.project != c.Project || l.source != c.Source {
		return 410, map[string]string{"reason": "expired"}
	}
	if c.Action == "revoke" {
		h.clear(l)
		delete(h.listeners, c.Session)
		return 200, map[string]bool{"revoked": true}
	}
	if l.stopped != "" {
		return 410, map[string]string{"reason": l.stopped}
	}
	l.idle = now.Add(120 * time.Second)
	switch c.Action {
	case "start":
		return 200, map[string]bool{"started": true}
	case "poll":
		items := make([]previewItem, 0, 5)
		for _, m := range l.queue {
			if now.Before(m.next) {
				continue
			}
			if m.Attempt >= 20 {
				l.stopped = "delivery_limit"
				h.clear(l)
				return 410, map[string]string{"reason": l.stopped}
			}
			m.Attempt++
			m.next = now.Add(time.Minute)
			items = append(items, *m)
			if len(items) == 5 {
				break
			}
		}
		return 200, map[string]any{"events": items}
	case "ack":
		for i, m := range l.queue {
			if m.ID == c.Message && m.Attempt > 0 {
				h.bytes -= len(m.Event)
				copy(l.queue[i:], l.queue[i+1:])
				l.queue[len(l.queue)-1] = nil
				l.queue = l.queue[:len(l.queue)-1]
				if len(l.acked) >= 1024 {
					l.acked = make(map[string]bool)
				}
				l.acked[c.Message] = true
				break
			}
		}
		if l.acked[c.Message] {
			return 200, map[string]bool{"acknowledged": true}
		}
		return 404, nil
	}
	return 400, nil
}

func (a api) localPreview(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	raw, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 1024))
	var c previewRequest
	now := time.Now()
	digest, ok := dashboardHistoryKeyDigest(r)
	if err != nil || !ok || json.Unmarshal(raw, &c) != nil || c.Project != r.Header.Get("X-Hookstride-Project") || !uuidPattern.MatchString(c.Source) || !uuidPattern.MatchString(c.Session) || c.Issued < now.Unix()-15 || c.Issued > now.Unix()+15 || c.Expires > now.Unix()+3615 || c.Expires <= now.Unix() {
		writeStoreError(w, errAuthorization)
		return
	}
	store := a.previewStore
	if store == nil || a.managedSources == nil || a.previewAuthorization == nil {
		writeError(w, 503, "preview unavailable")
		return
	}
	if err := a.previewAuthorization(r.Context(), digest, c.Project); err != nil {
		writeStoreError(w, err)
		return
	}
	var key []byte
	err = store.db.QueryRow(r.Context(), "SELECT public_key FROM hookstride_data.studio_verifier WHERE singleton AND expires_at>clock_timestamp()").Scan(&key)
	sig, e := base64.RawURLEncoding.DecodeString(r.Header.Get("X-Preview-Signature"))
	if err != nil || e != nil || len(key) != ed25519.PublicKeySize || !ed25519.Verify(key, append([]byte("hookstride:local-preview:v1\x00"), raw...), sig) {
		writeStoreError(w, errAuthorization)
		return
	}
	state, found, err := a.managedSources.getForProject(r.Context(), c.Source, c.Project)
	if err != nil || !found || state.Project != c.Project || state.ID != c.Source {
		writeStoreError(w, errAuthorization)
		return
	}
	status, data := a.previews.command(c, time.Now())
	writeJSON(w, status, data)
}

func (h *previewHub) sweep(ctx context.Context) {
	ticker := time.NewTicker(15 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case now := <-ticker.C:
			h.mu.Lock()
			h.expire(now)
			h.mu.Unlock()
		}
	}
}
