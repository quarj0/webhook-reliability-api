package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

const (
	replayProject   = "11111111-1111-4111-8111-111111111111"
	replayWorkspace = "22222222-2222-4222-8222-222222222222"
	replayHandoff   = "33333333-3333-4333-8333-333333333333"
	replayRequest   = "44444444-4444-4444-8444-444444444444"
	replayOriginal  = "55555555-5555-4555-8555-555555555555"
	replayCreated   = "66666666-6666-4666-8666-666666666666"
)

type replayFixture struct {
	writes int
	bulk   bool
}

func (f *replayFixture) dashboardReplayCall(_ context.Context, digest [32]byte, scope dashboardReplayScope, bulk bool, source, key string) (string, bool, error) {
	want := sha256.Sum256([]byte(strings.Join([]string{"whrr_" + strings.Repeat("ab", 32), replayProject, replayWorkspace, replayHandoff}, "\x00")))
	if digest != want || scope.project != replayProject || scope.workspace != replayWorkspace || scope.handoff != replayHandoff || (bulk && !f.bulk) {
		return "", false, errAuthorization
	}
	if source == "" && key == "" {
		return scope.project, false, nil
	}
	if key != replayRequest {
		return "", false, errConflict
	}
	if source != replayOriginal {
		return "", false, errNotFound
	}
	f.writes++
	return replayCreated, f.writes > 1, nil
}

func TestPrivateDashboardReplayHTTP(t *testing.T) {
	store := &replayFixture{}
	handler := api{admission: newProjectAdmission(2, 4, nil), replays: store}.routes()
	call := func(path, workspace string, ids ...string) *httptest.ResponseRecorder {
		method := http.MethodGet
		if len(ids) > 0 {
			method = http.MethodPost
		}
		body, _ := json.Marshal(bulkReplayRequest{EventIDs: ids})
		r := httptest.NewRequest(method, path, strings.NewReader(string(body)))
		r.Header.Set("Authorization", "Bearer whrr_"+strings.Repeat("ab", 32))
		r.Header.Set("X-Hookstride-Project", replayProject)
		r.Header.Set("X-Hookstride-Workspace", workspace)
		r.Header.Set("X-Hookstride-Handoff", replayHandoff)
		r.Header.Set("Idempotency-Key", replayRequest)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		return w
	}
	cap := call(privateReplayV2Base+"capability/", replayWorkspace)
	if cap.Code != 200 || cap.Header().Get(privateReplayV2Marker) != "1" || !strings.Contains(cap.Body.String(), `"bulk":false`) {
		t.Fatal(cap.Code, cap.Body.String())
	}
	single, bulk := privateReplayV2Base+"single/", privateReplayV2Base+"bulk/"
	if call("/go"+single, replayWorkspace, replayOriginal).Code != 404 || call(single, replayProject, replayOriginal).Code != 401 || call(bulk, replayWorkspace, replayOriginal).Code != 401 || store.writes != 0 {
		t.Fatal("invalid replay scope accepted")
	}
	for _, code := range []int{201, 200} {
		w := call(single, replayWorkspace, replayOriginal)
		var item bulkReplayItem
		if w.Code != code || json.Unmarshal(w.Body.Bytes(), &item) != nil || item.EventID != replayCreated || item.SourceID != replayOriginal || item.Status != code {
			t.Fatal(w.Code, w.Body.String())
		}
	}
	store.bulk = true
	if call(bulk, replayWorkspace, replayOriginal, replayOriginal).Code != 400 || store.writes != 2 {
		t.Fatal("duplicate input reached writer")
	}
	w := call(bulk, replayWorkspace, replayOriginal, replayCreated)
	if w.Code != 200 || !strings.Contains(w.Body.String(), "EVENT_NOT_FOUND") || !strings.Contains(w.Body.String(), replayCreated) {
		t.Fatal(w.Code, w.Body.String())
	}
}
