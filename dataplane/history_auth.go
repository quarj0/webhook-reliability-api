package main

import (
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"strings"
)

func historyKeyDigest(r *http.Request) ([32]byte, bool) {
	if digest, ok := keyDigest(r); ok {
		return digest, true
	}
	return dashboardHistoryKeyDigest(r)
}

func dashboardHistoryKeyDigest(r *http.Request) ([32]byte, bool) {
	scheme, token, ok := strings.Cut(r.Header.Get("Authorization"), " ")
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	const prefix = "whdr_"
	if !ok || !strings.EqualFold(scheme, "Bearer") || !strings.HasPrefix(token, prefix) ||
		len(token) != len(prefix)+64 || !uuidPattern.MatchString(project) {
		return [32]byte{}, false
	}
	if _, err := hex.DecodeString(token[len(prefix):]); err != nil {
		return [32]byte{}, false
	}
	return sha256.Sum256([]byte(token + "\x00" + project)), true
}
