package main

import (
	"net/http"
	"strings"

	"github.com/quarj0/webhook-reliability-api/dataplane/sources"
)

// enrichSourceHeaders clones incoming headers, strips any client-supplied
// internal context headers (preventing spoofing), and injects trusted
// request metadata for URL-, method-, or query-bound verification schemes.
func enrichSourceHeaders(r *http.Request) http.Header {
	cloned := r.Header.Clone()
	cloned.Del(sources.NotificationURLHeader)
	cloned.Del(sources.HTTPMethodHeader)
	cloned.Del(sources.DataIDHeader)

	if r.Host != "" {
		scheme := "https"
		if r.TLS == nil {
			if fwd := strings.TrimSpace(r.Header.Get("X-Forwarded-Proto")); fwd == "http" || fwd == "https" {
				scheme = fwd
			}
		}
		cloned.Set(sources.NotificationURLHeader, scheme+"://"+r.Host+r.URL.RequestURI())
	}
	if r.Method != "" {
		cloned.Set(sources.HTTPMethodHeader, r.Method)
	}
	if dataID := strings.TrimSpace(r.URL.Query().Get("data.id")); dataID != "" {
		cloned.Set(sources.DataIDHeader, dataID)
	}
	return cloned
}

// sourceCatalog returns read-only source metadata, not managed setup eligibility.
func (a api) sourceCatalog(w http.ResponseWriter, r *http.Request) {
	catalog := defaultSourceReg.Catalog()
	writeJSON(w, http.StatusOK, map[string]any{
		"total":      len(catalog),
		"sources":    catalog,
		"categories": defaultSourceReg.CatalogByCategory(),
	})
}