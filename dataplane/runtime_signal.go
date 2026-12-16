package main

import (
	"errors"
	"os"
	"strconv"
	"strings"
)

// Scratch containers cannot run the Python PID 1 probe used for Django.
// This command only observes the container's process signal disposition.
func checkRuntimeSignal() error {
	status, err := os.ReadFile("/proc/1/status")
	if err != nil {
		return errors.New("could not read process signal disposition")
	}
	return checkTermDisposition(string(status))
}

func checkTermDisposition(status string) error {
	const termMask = uint64(1 << 14)
	values := make(map[string]uint64, 2)
	for _, line := range strings.Split(status, "\n") {
		key, raw, ok := strings.Cut(line, ":")
		if !ok || (key != "SigCgt" && key != "SigIgn") {
			continue
		}
		if _, exists := values[key]; exists {
			return errors.New("duplicate process signal field")
		}
		value, err := strconv.ParseUint(strings.TrimSpace(raw), 16, 64)
		if err != nil {
			return errors.New("invalid process signal field")
		}
		values[key] = value
	}
	if len(values) != 2 || values["SigCgt"]&termMask == 0 || values["SigIgn"]&termMask != 0 {
		return errors.New("process has not installed a SIGTERM handler")
	}
	return nil
}
