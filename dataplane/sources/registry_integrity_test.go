package sources

import "testing"

func TestRegistryIntegrity(t *testing.T) {
	all := Providers()
	if len(all) != 102 {
		t.Fatalf("expected 102 providers, got %d", len(all))
	}

	seen := make(map[string]bool, len(all))
	forbidden := map[string]bool{
		"svix":     true,
		"hookdeck": true,
		"convoy":   true,
	}
	for _, p := range all {
		if seen[p.Slug] {
			t.Fatalf("duplicate provider slug: %s", p.Slug)
		}
		if forbidden[p.Slug] {
			t.Fatalf("competitor webhook platform must not be registered: %s", p.Slug)
		}
		if p.Category == "" {
			t.Fatalf("provider %s missing category", p.Slug)
		}
		if p.Scheme == "" {
			t.Fatalf("provider %s missing scheme", p.Slug)
		}
		seen[p.Slug] = true
	}

	grouped := DefaultRegistry().CatalogByCategory()
	if len(grouped) == 0 {
		t.Fatalf("expected non-empty CatalogByCategory()")
	}
}

func TestCatalogOmitsRetiredBraintree(t *testing.T) {
	registry := DefaultRegistry()
	if _, ok := registry.Get("braintree"); !ok {
		t.Fatal("internal Braintree spec must remain for existing references")
	}
	for _, entry := range registry.Catalog() {
		if entry.Slug == "braintree" {
			t.Fatal("retired Braintree integration must not be advertised")
		}
	}
	for _, entries := range registry.CatalogByCategory() {
		for _, entry := range entries {
			if entry.Slug == "braintree" {
				t.Fatal("retired Braintree integration must not be in the category picker")
			}
		}
	}
}
