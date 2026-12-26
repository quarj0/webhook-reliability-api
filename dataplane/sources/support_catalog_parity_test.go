package sources

import (
	"encoding/json"
	"os"
	"testing"
)

// Support's source count is derived from public catalog metadata, never a model
// guess. Keep its bundled snapshot in exact parity with the runtime registry.
func TestSupportCatalogParity(t *testing.T) {
	type publicEntry struct {
		Slug     string   `json:"slug"`
		Category Category `json:"category"`
		Verified bool     `json:"verified"`
	}
	raw, err := os.ReadFile("../../apps/support/native_source_catalog.json")
	if err != nil {
		t.Fatal(err)
	}
	var got []publicEntry
	if err := json.Unmarshal(raw, &got); err != nil {
		t.Fatal(err)
	}
	want := DefaultRegistry().Catalog()
	if len(got) != len(want) {
		t.Fatalf("support catalog has %d entries, runtime has %d", len(got), len(want))
	}
	for i, entry := range want {
		if got[i] != (publicEntry{entry.Slug, entry.Category, entry.Verified}) {
			t.Fatalf("support catalog differs at index %d: %s", i, entry.Slug)
		}
	}
}
