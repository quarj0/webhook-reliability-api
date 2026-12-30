package main

import (
	"errors"
	"strconv"
)

// Split, rather than increase, the existing four-connection reader budget.
// Zero keeps the deployed shared-reader behavior. At least one connection
// remains for history and other reads, and no new database is required.
func admissionReaderBudget(raw string, admissionEnabled bool) (history, auth int32, err error) {
	const total = 4
	if raw == "" || raw == "0" {
		return total, 0, nil
	}
	n, parseErr := strconv.Atoi(raw)
	if parseErr != nil || n < 1 || n >= total || !admissionEnabled {
		return 0, 0, errors.New("HOOKSTRIDE_GO_AUTH_POOL_MAX_CONNS must be 0 or 1..3 with admission enabled")
	}
	return int32(total - n), int32(n), nil
}
