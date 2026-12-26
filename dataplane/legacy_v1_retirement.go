package main

import (
	"errors"
	"strings"
)

// Carry the existing Django migration switch into Go. Empty retains legacy
// compatibility while awaiting an independently verified retirement rollout.
// An explicitly false flag unmounts rather than redirecting credentialed writes.
func legacyWebhookRetirement(value string, present bool) (bool, error) {
	if !present {
		return false, nil
	}
	switch strings.ToLower(strings.TrimSpace(value)) {
	case "1", "true", "yes", "on":
		return false, nil
	case "0", "false", "no", "off":
		return true, nil
	default:
		return false, errors.New("invalid legacy webhook API compatibility setting")
	}
}
