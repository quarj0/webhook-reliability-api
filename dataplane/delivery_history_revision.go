package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
)

// The existing export-sized list mode requires a project-bound dashboard
// credential and caps both the row count and the history count query. Hash
// recent metadata internally. Periodic stream rotation catches up changes
// outside this recent window through the ordinary history API.
func (a api) recentDeliveryRevision(ctx context.Context, digest [32]byte, project string) (json.RawMessage, error) {
	const limit = 25
	page, err := a.reads.list(ctx, digest, eventListOptions{limit: limit, export: true})
	if err != nil {
		return nil, err
	}
	var rows []json.RawMessage
	if len(page.Results) > 64*1024 || json.Unmarshal(page.Results, &rows) != nil ||
		rows == nil || len(rows) > limit || page.Count < int64(len(rows)) || page.Count > limit+1 {
		return nil, errors.New("invalid recent history revision snapshot")
	}
	hash := sha256.New()
	hash.Write([]byte(project))
	hash.Write([]byte{0})
	hash.Write(page.Results)
	return json.Marshal(map[string]string{"project": project, "revision": hex.EncodeToString(hash.Sum(nil))})
}
