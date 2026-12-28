package main

import (
	_ "embed"
	"regexp"
	"strings"
	"testing"
)

//go:embed event_plan_inbound_acceptance.sql
var versionedProviderSQL string

func TestVersionedSingleBodyProviderRosterMatchesActualRegistry(t *testing.T) {
	start := strings.Index(versionedProviderSQL, "SELECT provider=ANY(ARRAY[")
	if start < 0 { t.Fatal("independent SQL roster not found") }
	end := strings.Index(versionedProviderSQL[start:], "]::text[])")
	if end < 0 { t.Fatal("independent SQL roster is not bounded") }
	literal := regexp.MustCompile("'([a-z0-9_]+)'")
	sqlRoster := map[string]bool{}
	for _, match := range literal.FindAllStringSubmatch(versionedProviderSQL[start:start+end], -1) {
		if sqlRoster[match[1]] { t.Fatal("duplicate SQL provider", match[1]) }
		sqlRoster[match[1]] = true
	}
	const expected = 79
	if len(sqlRoster) != expected { t.Fatalf("SQL roster %d want %d",len(sqlRoster),expected) }
	for _, spec := range defaultSourceReg.List() {
		if got := versionedManagedProvider(spec.Slug); got != sqlRoster[spec.Slug] {
			t.Fatalf("registry/SQL provider mismatch: %s", spec.Slug)
		}
		delete(sqlRoster,spec.Slug)
	}
	if len(sqlRoster)!=0 { t.Fatal("SQL contains unknown registry providers") }
	for _, provider := range []string{"gocardless","hubspot"} {
		if !versionedBatchProvider(provider) { t.Fatal("authenticated batch provider absent",provider) }
	}
	for _, unsupported := range []string{"braintree","hubspot","gocardless","okta","twilio","mailgun","unknown"} {
		if versionedManagedProvider(unsupported) { t.Fatal("unsafe single shape became billable",unsupported) }
		if unsupported!="hubspot" && unsupported!="gocardless" && versionedBatchProvider(unsupported) {
			t.Fatal("unsafe batch shape became billable",unsupported)
		}
	}
}
