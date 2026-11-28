package main

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
)

func TestInboundConditionsRouteSignedFields(t *testing.T) {
	paid := "paid"
	first := "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
	second := "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
	source := inboundSource{Provider: "custom", Routes: []inboundRoute{
		{Pattern: "order.*", Destination: first, Conditions: []routeCondition{
			{Path: []string{"data", "status"}, Operator: "equals", Value: &paid},
			{Path: []string{"data", "reference"}, Operator: "exists"},
		}},
		{Pattern: "order.*", Destination: second},
		{Pattern: "order.paid", Destination: second},
	}}
	for _, tc := range []struct {
		data string
		want []string
	}{
		{`{"status":"paid","reference":"abc"}`, []string{first, second}},
		{`{"status":"paid"}`, []string{second}},
		{`{"status":"PAID","reference":1}`, []string{second}},
		{`{"status":null,"reference":"abc"}`, []string{second}},
		{`{"status":1,"reference":"abc"}`, []string{second}},
		{`[{"status":"paid","reference":"abc"}]`, []string{second}},
	} {
		msg, err := parseInbound(source, []byte(`{"type":"order.paid","data":`+tc.data+`}`))
		if err != nil || !slices.Equal(msg.Destinations, tc.want) {
			t.Fatalf("routing %s: %+v %v", tc.data, msg.Destinations, err)
		}
	}
}

func TestInboundConditionsFailClosed(t *testing.T) {
	empty := ""
	var data map[string]json.RawMessage
	if err := json.Unmarshal([]byte(`{"empty":"","null":null,"list":[{"value":1}]}`), &data); err != nil {
		t.Fatal(err)
	}
	if !routeConditionsMatch(data, []routeCondition{{Path: []string{"empty"}, Operator: "equals", Value: &empty}}) {
		t.Fatal("empty string must be distinct from missing or null")
	}
	for _, condition := range []routeCondition{
		{Path: []string{"null"}, Operator: "equals", Value: &empty},
		{Path: []string{"missing"}, Operator: "equals", Value: &empty},
		{Path: []string{"list", "0"}, Operator: "exists"},
		{Path: []string{"empty"}, Operator: "unsupported"},
		{Path: []string{"empty"}, Operator: "exists", Value: &empty},
		{Path: []string{"empty"}, Operator: "equals"},
		{Path: []string{strings.Repeat("a", 129)}, Operator: "exists"},
		{Operator: "exists"},
	} {
		if routeConditionsMatch(data, []routeCondition{condition}) {
			t.Fatalf("unexpected match: %+v", condition)
		}
	}
	if !routeConditionsMatch(data, []routeCondition{{Path: []string{"null"}, Operator: "exists"}}) {
		t.Fatal("explicit null is present")
	}
	if validRouteConditions(make([]routeCondition, 9)) {
		t.Fatal("condition cap not enforced")
	}
}
