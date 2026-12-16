package main

import (
	"encoding/json"
	"testing"
)

func TestTypedRouteContract(t *testing.T) {
	for _, tc := range []struct {
		condition string
		payload string
		want bool
	}{
		{`{"mode":"all","rules":[{"path":"data.amount","op":"eq","value":25},{"path":"data.id","op":"exists"}]}`, `{"data":{"amount":25.0,"id":null}}`, true},
		{`{"mode":"all","rules":[{"path":"data.amount","op":"eq","value":25},{"path":"data.id","op":"exists"}]}`, `{"data":{"amount":"25","id":null}}`, false},
		{`{"mode":"any","rules":[{"path":"data.paid","op":"eq","value":true},{"path":"data.id","op":"exists"}]}`, `{"data":{"paid":1,"id":null}}`, true},
		{`{"mode":"all","rules":[{"path":"data.paid","op":"eq","value":true}]}`, `{"data":{"paid":1}}`, false},
		{`{"mode":"all","rules":[{"path":"data.id","op":"eq","value":null}]}`, `{"data":{}}`, false},
		{`{"mode":"all","rules":[{"path":"data.id","op":"eq","value":null}]}`, `{"data":{"id":null}}`, true},
		{`[{"path":["status"],"operator":"equals","value":"paid"}]`, `{"status":"paid"}`, true},
	} {
		var route inboundRoute
		if err := json.Unmarshal([]byte(`{"event_pattern":"*","destination":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","conditions":`+tc.condition+`}`), &route); err != nil { t.Fatal(err) }
		var data map[string]json.RawMessage
		if err := json.Unmarshal([]byte(tc.payload), &data); err != nil { t.Fatal(err) }
		if route.matchesConditions(data) != tc.want { t.Fatalf("unexpected result: %s / %s", tc.condition, tc.payload) }
		encoded, err := json.Marshal(route)
		if err != nil { t.Fatal(err) }
		var roundTrip inboundRoute
		if err := json.Unmarshal(encoded, &roundTrip); err != nil || roundTrip.matchesConditions(data) != tc.want { t.Fatalf("round trip: %s %v", encoded, err) }
		if route.TypedConditions != nil {
			var legacy struct { Conditions []routeCondition `json:"conditions"` }
			if json.Unmarshal(encoded, &legacy) == nil { t.Fatal("old runtime must reject the typed wire object") }
		}
	}
}

func TestTypedRouteInvalidContract(t *testing.T) {
	for _, raw := range []string{
		`{"mode":"all","rules":[]}`,
		`{"mode":"none","rules":[{"path":"data.id","op":"exists"}]}`,
		`{"mode":"all","rules":[{"path":"data.id","op":"exists","value":null}]}`,
		`{"mode":"all","rules":[{"path":"data.id","op":"eq"}]}`,
		`{"mode":"all","rules":[{"path":"data.id","op":"eq","value":[]}]}`,
		`{"mode":"all","rules":[{"path":"data.constructor","op":"exists"}]}`,
		`{"mode":"all","rules":[{"path":"data.id","op":"exists","unexpected":true}]}`,
	} {
		var route inboundRoute
		if json.Unmarshal([]byte(`{"conditions":`+raw+`}`), &route) == nil { t.Fatalf("accepted invalid contract: %s", raw) }
	}
}
