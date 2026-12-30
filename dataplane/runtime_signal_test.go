package main

import "testing"

func TestRuntimeSignalDisposition(t *testing.T) {
	for _, tc := range []struct {
		name, status string
		want         bool
	}{
		{"handled", "SigCgt:\t0000000000004000\nSigIgn:\t0\n", true},
		{"missing", "SigCgt:\t4000\n", false},
		{"default", "SigCgt:\t0\nSigIgn:\t0\n", false},
		{"ignored", "SigCgt:\t4000\nSigIgn:\t4000\n", false},
		{"duplicate", "SigCgt:\t4000\nSigCgt:\t4000\nSigIgn:\t0\n", false},
		{"invalid", "SigCgt:\twrong\nSigIgn:\t0\n", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if got := checkTermDisposition(tc.status) == nil; got != tc.want {
				t.Fatalf("signal readiness = %v, want %v", got, tc.want)
			}
		})
	}
}
