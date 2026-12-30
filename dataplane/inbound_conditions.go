package main

import (
	"encoding/json"
	"strings"
	"unicode/utf8"
)

// Conditions are ANDed within a route; matching routes are ORed by destination.
// Only signed JSON object fields are inspected. No scripts, regular expressions,
// coercion, array traversal or unsigned header inputs are supported.
type routeCondition struct {
	Path []string `json:"path"`
	Operator string `json:"operator"`
	Value *string `json:"value,omitempty"`
}

func validRouteConditions(conditions []routeCondition) bool {
	if len(conditions) > 8 {
		return false
	}
	for _, c := range conditions {
		if len(c.Path) == 0 || len(c.Path) > 8 {
			return false
		}
		for _, key := range c.Path {
			if len(key) == 0 || len(key) > 128 || !utf8.ValidString(key) || strings.ContainsRune(key, 0) {
				return false
			}
		}
		switch c.Operator {
		case "equals", "not_equals", "prefix":
			if c.Value == nil || len(*c.Value) > 512 || !utf8.ValidString(*c.Value) || strings.ContainsRune(*c.Value, 0) {
				return false
			}
		case "exists", "not_exists":
			if c.Value != nil {
				return false
			}
		default:
			return false
		}
	}
	return true
}

func routeConditionsMatch(data map[string]json.RawMessage, conditions []routeCondition) bool {
	if !validRouteConditions(conditions) {
		return false
	}
	for _, c := range conditions {
		value, found := routeField(data, c.Path)
		if c.Operator == "not_exists" {
			if found {
				return false
			}
			continue
		}
		if !found {
			return false
		}
		if c.Operator == "exists" {
			continue
		}
		var actual *string
		if json.Unmarshal(value, &actual) != nil || actual == nil {
			return false
		}
		switch c.Operator {
		case "equals":
			if *actual != *c.Value { return false }
		case "not_equals":
			if *actual == *c.Value { return false }
		case "prefix":
			if !strings.HasPrefix(*actual, *c.Value) { return false }
		}
	}
	return true
}

func routeField(data map[string]json.RawMessage, path []string) (json.RawMessage, bool) {
	for i, key := range path {
		value, exists := data[key]
		if !exists {
			return nil, false
		}
		if i == len(path)-1 {
			return value, true
		}
		var nested map[string]json.RawMessage
		if json.Unmarshal(value, &nested) != nil || nested == nil {
			return nil, false
		}
		data = nested
	}
	return nil, false
}
