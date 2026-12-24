// Package sources implements the Hookstride incoming webhook source registry,
// declarative provider specifications, and constant-time raw-body verifiers.
package sources

import "errors"

// Verification errors returned by Registry.Verify.
var (
	ErrUnknownProvider    = errors.New("sources: unknown provider")
	ErrMissingSecret      = errors.New("sources: missing signing secret")
	ErrMissingSignature   = errors.New("sources: missing signature header")
	ErrInvalidSignature   = errors.New("sources: invalid signature")
	ErrInvalidTimestamp   = errors.New("sources: invalid or missing timestamp")
	ErrTimestampOutOfSkew = errors.New("sources: timestamp outside tolerance window")
	ErrUnsupportedScheme  = errors.New("sources: unsupported verification scheme")
)

// Scheme identifies the reusable cryptographic verification algorithm.
type Scheme string

const (
	// Core schemes (verifiers.go)
	SchemeHMACBody         Scheme = "hmac_body"
	SchemeHMACPrefixedTS   Scheme = "hmac_prefixed_ts"
	SchemeKVTimestampHMAC  Scheme = "kv_timestamp_hmac"
	SchemeStandardWebhooks Scheme = "standard_webhooks"
	SchemeSharedSecretHdr  Scheme = "shared_secret_header"
	SchemeEd25519Timestamp Scheme = "ed25519_timestamp"

	// Extended schemes (verifiers_extended.go)
	SchemeVersionedListHMAC   Scheme = "versioned_list_hmac"
	SchemeHMACConcatTS        Scheme = "hmac_concat_ts"
	SchemeHMACURLBody         Scheme = "hmac_url_body"
	SchemePayPalRSA           Scheme = "paypal_rsa"
	SchemeHMACBodySuffixTS    Scheme = "hmac_body_suffix_ts"
	SchemeSendGridECDSA       Scheme = "sendgrid_ecdsa"
	SchemeMercadoPagoManifest Scheme = "mercadopago_manifest"
	SchemeMailgunBody         Scheme = "mailgun_body"
	SchemeHubSpotV3           Scheme = "hubspot_v3"
	SchemeTwilioHMAC          Scheme = "twilio_hmac"
	SchemeAdyenHeader         Scheme = "adyen_header"
	SchemeNetlifyJWS          Scheme = "netlify_jws"
	SchemeHMACBodyURL         Scheme = "hmac_body_url"
	SchemeFigmaPasscode       Scheme = "figma_passcode"
	SchemeBraintreeForm        Scheme = "braintree_form"
	SchemeRecurlySignature     Scheme = "recurly_signature"
	SchemeTelnyxEd25519        Scheme = "telnyx_ed25519"
	SchemePersonaSignature     Scheme = "persona_signature"
	SchemeSumsubDigest         Scheme = "sumsub_digest"
	SchemeCloudinarySignature  Scheme = "cloudinary_signature"
	SchemeJWTHS256             Scheme = "jwt_hs256"
	SchemeDropboxSignEventHash Scheme = "dropbox_sign_event_hash"
)

// Internal ingress-injected context headers used by URL-, method-, or query-bound schemes.
const (
	NotificationURLHeader = "X-Hookstride-Notification-URL"
	HTTPMethodHeader      = "X-Hookstride-HTTP-Method"
	DataIDHeader          = "X-Hookstride-Data-ID"
)

// HashAlg specifies the HMAC digest algorithm.
type HashAlg string

const (
	HashSHA256 HashAlg = "sha256"
	HashSHA512 HashAlg = "sha512"
	HashSHA1   HashAlg = "sha1"
)

// Encoding specifies how the signature digest is serialized in the header.
type Encoding string

const (
	EncodingHex       Encoding = "hex"
	EncodingBase64    Encoding = "base64"
	EncodingBase64URL Encoding = "base64url"
)

// Category groups sources in API responses and the dashboard source picker.
type Category string

const (
	CategoryCustom       Category = "custom"
	CategoryPayments     Category = "payments"
	CategoryCommerce     Category = "commerce"
	CategoryDeveloper    Category = "developer"
	CategoryMessaging    Category = "messaging"
	CategoryIdentity     Category = "identity"
	CategoryProductivity Category = "productivity"
	CategoryPlatform     Category = "platform"
)

// ProviderSpec declaratively describes one native incoming webhook source.
type ProviderSpec struct {
	Slug                 string
	DisplayName          string
	Category             Category
	DocsURL              string
	Scheme               Scheme
	Hash                 HashAlg
	Encoding             Encoding
	SignatureHeader      string
	TimestampHeader      string
	IDHeader             string // Used by Standard Webhooks
	EventTypeHeader      string
	EventTypeJSONPath    string
	DeliveryIDHeader     string
	SignaturePrefix      string // e.g. "sha256=", "v0=", "hmac-sha256="
	KVSeparator          string // e.g. "," (Stripe) or ";" (Paddle)
	KVTimestampKey       string // e.g. "t" (Stripe) or "ts" (Paddle)
	KVSignatureKey       string // e.g. "v1" (Stripe) or "h1" (Paddle)
	TimestampPrefix      string // e.g. "v0" (Slack: "v0:{ts}:{body}")
	TimestampSeparator   string // e.g. "." (default) or ":" (Slack)
	TimestampTolerance   int64  // Seconds; 0 uses default 300s
	TimestampInMillis    bool   // True for 13-digit Unix millisecond timestamps
	RequireTimestamp     bool
	SecretPrefixToStrip  string // e.g. "whsec_" for Standard Webhooks
	Base64DecodeSecret   bool   // True for base64-encoded HMAC secrets
	AcceptMultipleKVKeys bool   // Allow key rotation (multiple v1= / h1= entries)
	Verified             bool
}

// CatalogEntry is the public read-only metadata view safe for UI source pickers.
type CatalogEntry struct {
	Slug              string   `json:"slug"`
	DisplayName       string   `json:"display_name"`
	Category          Category `json:"category"`
	DocsURL           string   `json:"docs_url,omitempty"`
	Scheme            Scheme   `json:"scheme"`
	SignatureHeader   string   `json:"signature_header"`
	RequiresTimestamp bool     `json:"requires_timestamp"`
	Verified          bool     `json:"verified"`
}

// ToCatalogEntry strips internal verifier flags and returns public metadata.
func (s ProviderSpec) ToCatalogEntry() CatalogEntry {
	return CatalogEntry{
		Slug:              s.Slug,
		DisplayName:       s.DisplayName,
		Category:          s.Category,
		DocsURL:           s.DocsURL,
		Scheme:            s.Scheme,
		SignatureHeader:   s.SignatureHeader,
		RequiresTimestamp: s.RequireTimestamp,
		Verified:          s.Verified,
	}
}
