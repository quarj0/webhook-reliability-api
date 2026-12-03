package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"strings"
	"unicode/utf8"
)

// The conditions wire field accepts the legacy array or the typed object.
// Older Go binaries reject the object instead of treating it as no predicate.
type typedRouteConditionSet struct {
	Mode string `json:"mode"`
	Rules []typedRouteRule `json:"rules"`
}

type typedRouteRule struct {
	Path string `json:"path"`
	Op string `json:"op"`
	Value json.RawMessage `json:"value,omitempty"`
}

type inboundRouteWire inboundRoute

func (r *inboundRoute) UnmarshalJSON(raw []byte) error {
	var wire struct {
		*inboundRouteWire
		Conditions json.RawMessage `json:"conditions"`
	}
	var decoded inboundRoute
	wire.inboundRouteWire = (*inboundRouteWire)(&decoded)
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	if err := decodeOne(d, &wire); err != nil {
		return err
	}
	condition := bytes.TrimSpace(wire.Conditions)
	switch {
	case len(condition) == 0, bytes.Equal(condition, []byte("null")):
	case condition[0] == '[':
		d := json.NewDecoder(bytes.NewReader(condition))
		d.DisallowUnknownFields()
		if err := decodeOne(d, &decoded.Conditions); err != nil { return err }
	case condition[0] == '{':
		d := json.NewDecoder(bytes.NewReader(condition))
		d.DisallowUnknownFields()
		if err := decodeOne(d, &decoded.TypedConditions); err != nil { return err }
	default:
		return fmt.Errorf("invalid routing conditions")
	}
	if !decoded.validConditions() { return fmt.Errorf("invalid routing conditions") }
	*r = decoded
	return nil
}

func (r inboundRoute) MarshalJSON() ([]byte, error) {
	if !r.validConditions() { return nil, fmt.Errorf("invalid routing conditions") }
	if r.TypedConditions == nil { return json.Marshal(inboundRouteWire(r)) }
	return json.Marshal(struct {
		inboundRouteWire
		Conditions *typedRouteConditionSet `json:"conditions"`
	}{inboundRouteWire(r), r.TypedConditions})
}

var typedRoutePath = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$`)

func validTypedRouteConditions(set *typedRouteConditionSet) bool {
	if set == nil || (set.Mode != "all" && set.Mode != "any") || len(set.Rules) < 1 || len(set.Rules) > 5 {
		return false
	}
	seen := map[string]bool{}
	total := 0
	for _, rule := range set.Rules {
		if len(rule.Path) > 160 || !typedRoutePath.MatchString(rule.Path) { return false }
		parts := strings.Split(rule.Path, ".")
		if len(parts) > 8 { return false }
		for _, part := range parts {
			if part == "__proto__" || part == "constructor" || part == "prototype" { return false }
		}
		switch rule.Op {
		case "exists":
			if len(rule.Value) != 0 { return false }
		case "eq":
			value, ok := typedScalar(rule.Value)
			if !ok { return false }
			switch v := value.(type) {
			case string:
				if utf8.RuneCountInString(v) > 255 { return false }
			case float64:
				if math.Abs(v) > 9007199254740991 { return false }
			}
		default:
			return false
		}
		key, err := json.Marshal(rule)
		if err != nil || seen[string(key)] { return false }
		seen[string(key)] = true
		total += len(key)
		if total > 4096 { return false }
	}
	return true
}

func typedScalar(raw json.RawMessage) (any, bool) {
	if len(raw) == 0 { return nil, false }
	var v any
	if json.Unmarshal(raw, &v) != nil { return nil, false }
	switch value := v.(type) {
	case nil, bool, string:
		return value, true
	case float64:
		return value, !math.IsNaN(value) && !math.IsInf(value, 0)
	default:
		return nil, false
	}
}

func (r inboundRoute) validConditions() bool {
	if r.TypedConditions != nil {
		return len(r.Conditions) == 0 && validTypedRouteConditions(r.TypedConditions)
	}
	return validRouteConditions(r.Conditions)
}

func (r inboundRoute) matchesConditions(data map[string]json.RawMessage) bool {
	if !r.validConditions() { return false }
	if r.TypedConditions == nil { return routeConditionsMatch(data, r.Conditions) }
	set := r.TypedConditions
	for _, rule := range set.Rules {
		raw, present := routeField(data, strings.Split(rule.Path, "."))
		match := present
		if present && rule.Op == "eq" {
			actual, ok := typedScalar(raw)
			expected, valid := typedScalar(rule.Value)
			match = ok && valid && actual == expected
		}
		if set.Mode == "all" && !match { return false }
		if set.Mode == "any" && match { return true }
	}
	return set.Mode == "all"
}
