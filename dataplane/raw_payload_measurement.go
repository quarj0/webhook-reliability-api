package main

import (
	"strings"

	"github.com/quarj0/webhook-reliability-api/dataplane/sources"
)

// Measured numeric metadata only. This is not spend authority or a change to
// legacy acceptance, the canonical fingerprint, signatures or stored JSON.
type rawPayloadOrigin uint8

const (
	rawOutboundJSON rawPayloadOrigin = iota + 1
	rawStudioAcceptedJSON
	rawGeneratedTest
	rawGeneratedReplay
	rawInboundJSON
	rawInboundBatchRecord
	rawPartialInboundJSON
	rawPartialInboundBatchRecord
	rawInboundFormWire
	rawExtractedCallbackJSON
	rawObservedWire
)

type rawPayloadMeasurement struct {
	bytes  int
	origin rawPayloadOrigin
}

func measureRawPayload(raw []byte, origin rawPayloadOrigin) rawPayloadMeasurement {
	return rawPayloadMeasurement{bytes: len(raw), origin: origin}
}

func measureOutboundPayloads(items []delivery, origin rawPayloadOrigin) map[string]rawPayloadMeasurement {
	sizes := make(map[string]rawPayloadMeasurement, len(items))
	for _, item := range items {
		sizes[strings.ToLower(item.Endpoint)] = measureRawPayload(item.Payload, origin)
	}
	return sizes
}

// Raw-byte binding depends on the actual registered verifier scheme, not the
// content type. Unknown, shared-secret/header-only, partial-body, canonical
// form, and PayPal CRC32 schemes remain non-payable metadata until a reviewed
// provider-specific contract. This does not alter any verifier or admission.
func inboundRawPayloadOrigin(provider, media string, batch bool) rawPayloadOrigin {
	if media == "application/x-www-form-urlencoded" {
		return rawInboundFormWire
	}
	spec, ok := defaultSourceReg.Get(provider)
	if ok {
		switch spec.Scheme {
		case sources.SchemeHMACBody, sources.SchemeHMACPrefixedTS,
			sources.SchemeKVTimestampHMAC, sources.SchemeStandardWebhooks,
			sources.SchemeEd25519Timestamp, sources.SchemeVersionedListHMAC,
			sources.SchemeHMACConcatTS, sources.SchemeHMACURLBody,
			sources.SchemeHMACBodySuffixTS, sources.SchemeSendGridECDSA,
			sources.SchemeHubSpotV3, sources.SchemeAdyenHeader, sources.SchemeNetlifyJWS,
			sources.SchemeHMACBodyURL, sources.SchemeRecurlySignature,
			sources.SchemeTelnyxEd25519, sources.SchemePersonaSignature,
			sources.SchemeSumsubDigest, sources.SchemeCloudinarySignature:
			if batch {
				return rawInboundBatchRecord
			}
			return rawInboundJSON
		}
	}
	if batch {
		return rawPartialInboundBatchRecord
	}
	return rawPartialInboundJSON
}

// proposedPayloadUnits is the approved arithmetic, not actual billing. A
// non-validated or unsupported measurement stays unavailable. In particular
// unsigned envelope overhead and form wire encodings cannot silently be
// selected as payable length; provider-specific authority must come first.
func (m rawPayloadMeasurement) proposedPayloadUnits() (int64, bool) {
	if m.bytes <= 0 || m.bytes > maxPayload {
		return 0, false
	}
	switch m.origin {
	case rawOutboundJSON, rawStudioAcceptedJSON, rawGeneratedTest, rawGeneratedReplay,
		rawInboundJSON, rawInboundBatchRecord:
		return int64((m.bytes + 65535) / 65536), true
	default:
		return 0, false
	}
}
