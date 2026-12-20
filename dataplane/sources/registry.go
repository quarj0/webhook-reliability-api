package sources

import (
	"net/http"
	"sort"
	"strings"
	"time"
)

// Registry holds all registered native incoming webhook provider specs.
type Registry struct {
	bySlug map[string]ProviderSpec
}

// NewRegistry creates a Registry initialized with the given provider specs.
func NewRegistry(specs ...ProviderSpec) *Registry {
	m := make(map[string]ProviderSpec, len(specs))
	for _, s := range specs {
		slug := strings.ToLower(strings.TrimSpace(s.Slug))
		if slug == "" {
			continue
		}
		s.Slug = slug
		m[slug] = s
	}
	return &Registry{bySlug: m}
}

// DefaultRegistry returns the built-in verified native source registry.
func DefaultRegistry() *Registry {
	return NewRegistry(Providers()...)
}

// Get looks up a provider specification by slug (case-insensitive).
func (r *Registry) Get(slug string) (ProviderSpec, bool) {
	s, ok := r.bySlug[strings.ToLower(strings.TrimSpace(slug))]
	return s, ok
}

// List returns all registered provider specs sorted by slug.
func (r *Registry) List() []ProviderSpec {
	out := make([]ProviderSpec, 0, len(r.bySlug))
	for _, s := range r.bySlug {
		out = append(out, s)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Slug < out[j].Slug })
	return out
}

// Catalog returns public read-only metadata entries sorted by slug.
func (r *Registry) Catalog() []CatalogEntry {
	specs := r.List()
	out := make([]CatalogEntry, 0, len(specs))
	for _, s := range specs {
		// Retired from the integration catalog. Keep the internal spec so
		// existing references still fail closed rather than changing semantics.
		if s.Slug == "braintree" {
			continue
		}
		out = append(out, s.ToCatalogEntry())
	}
	return out
}

// CatalogByCategory groups public catalog entries by category for UI pickers.
func (r *Registry) CatalogByCategory() map[Category][]CatalogEntry {
	grouped := make(map[Category][]CatalogEntry)
	for _, entry := range r.Catalog() {
		grouped[entry.Category] = append(grouped[entry.Category], entry)
	}
	return grouped
}

// Verify authenticates an unmodified raw HTTP webhook body against the
// provider's declared verification scheme. Fails closed on unknown providers,
// empty secrets, missing headers, expired timestamps, or bad signatures.
func (r *Registry) Verify(slug, secret string, headers http.Header, body []byte, now time.Time) error {
	spec, ok := r.Get(slug)
	if !ok {
		return ErrUnknownProvider
	}
	if strings.TrimSpace(secret) == "" {
		return ErrMissingSecret
	}
	if now.IsZero() {
		now = time.Now()
	}

	switch spec.Scheme {
	// Core schemes
	case SchemeHMACBody:
		return verifyHMACBody(spec, secret, headers, body, now)
	case SchemeHMACPrefixedTS:
		return verifyHMACPrefixedTS(spec, secret, headers, body, now)
	case SchemeKVTimestampHMAC:
		return verifyKVTimestampHMAC(spec, secret, headers, body, now)
	case SchemeStandardWebhooks:
		return verifyStandardWebhooks(spec, secret, headers, body, now)
	case SchemeSharedSecretHdr:
		return verifySharedSecretHeader(spec, secret, headers)
	case SchemeEd25519Timestamp:
		return verifyEd25519Timestamp(spec, secret, headers, body, now)

	// Extended schemes
	case SchemeVersionedListHMAC:
		return verifyVersionedListHMAC(spec, secret, headers, body)
	case SchemeHMACConcatTS:
		return verifyHMACConcatTS(spec, secret, headers, body, now)
	case SchemeHMACURLBody:
		return verifyHMACURLBody(spec, secret, headers, body)
	case SchemePayPalRSA:
		return verifyPayPalRSA(spec, secret, headers, body, now)
	case SchemeHMACBodySuffixTS:
		return verifyHMACBodySuffixTS(spec, secret, headers, body, now)
	case SchemeSendGridECDSA:
		return verifySendGridECDSA(spec, secret, headers, body, now)
	case SchemeMercadoPagoManifest:
		return verifyMercadoPagoManifest(spec, secret, headers, now)
	case SchemeMailgunBody:
		return verifyMailgunBody(spec, secret, body, now)
	case SchemeHubSpotV3:
		return verifyHubSpotV3(spec, secret, headers, body, now)
	case SchemeTwilioHMAC:
		return verifyTwilioHMAC(spec, secret, headers, body)
	case SchemeAdyenHeader:
		return verifyAdyenHeader(spec, secret, headers, body)
	case SchemeNetlifyJWS:
		return verifyNetlifyJWS(spec, secret, headers, body)
	case SchemeHMACBodyURL:
		return verifyHMACBodyURL(spec, secret, headers, body)
	case SchemeFigmaPasscode:
		return verifyFigmaPasscode(secret, body)
	case SchemeBraintreeForm:
		// Catalog metadata only until a supported secure verifier is in use.
		return ErrUnsupportedScheme
	case SchemeRecurlySignature:
		return verifyRecurlySignature(spec, secret, headers, body, now)
	case SchemeTelnyxEd25519:
		return verifyTelnyxEd25519(spec, secret, headers, body, now)
	case SchemePersonaSignature:
		return verifyPersonaSignature(spec, secret, headers, body, now)
	case SchemeSumsubDigest:
		return verifySumsubDigest(spec, secret, headers, body)
	case SchemeCloudinarySignature:
		return verifyCloudinarySignature(spec, secret, headers, body, now)
	case SchemeJWTHS256:
		return verifyJWTHS256(spec, secret, headers, now)
	case SchemeDropboxSignEventHash:
		return verifyDropboxSignEventHash(secret, body)
	default:
		return ErrUnsupportedScheme
	}
}
