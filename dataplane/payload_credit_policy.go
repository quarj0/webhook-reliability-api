package main

import "errors"

// Candidate commercial policy. It is deliberately not called by the live
// acceptance, replay, quota or receipt path. A future versioned offer and
// an immutable account entitlement must select it before any payable debit.
const (
	legacyPayloadUnitPolicy = "event-v1"
	sizedPayloadUnitPolicy  = "payload-64kib-v1"
	payloadCreditUnitBytes  = 64 * 1024
)

func candidatePayloadCreditUnits(policy string, uncompressedBytes int) (int, error) {
	if uncompressedBytes < 0 || uncompressedBytes > maxPayload {
		return 0, errors.New("payload size outside supported range")
	}
	switch policy {
	case legacyPayloadUnitPolicy:
		return 1, nil
	case sizedPayloadUnitPolicy:
		return max(1, (uncompressedBytes+payloadCreditUnitBytes-1)/payloadCreditUnitBytes), nil
	default:
		return 0, errors.New("unsupported payload credit policy")
	}
}
