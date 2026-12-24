"""Non-payable, versioned payload credit calculation for commercial review.

Callers must supply the authoritative pre-compression byte count; this
module neither authorizes a request nor debits, creates or changes receipts.
"""

LEGACY_PAYLOAD_UNIT_POLICY = "event-v1"
SIZED_PAYLOAD_UNIT_POLICY = "payload-64kib-v1"
PAYLOAD_CREDIT_UNIT_BYTES = 64 * 1024
MAX_PAYLOAD_BYTES = 256 * 1024


def candidate_payload_credit_units(policy: str, uncompressed_bytes: int) -> int:
    """Calculate candidate credits without changing legacy purchased terms."""
    if type(uncompressed_bytes) is not int or not 0 <= uncompressed_bytes <= MAX_PAYLOAD_BYTES:
        raise ValueError("payload size outside supported range")
    if policy == LEGACY_PAYLOAD_UNIT_POLICY:
        return 1
    if policy != SIZED_PAYLOAD_UNIT_POLICY:
        raise ValueError("unsupported payload credit policy")
    return max(1, (uncompressed_bytes + PAYLOAD_CREDIT_UNIT_BYTES - 1) // PAYLOAD_CREDIT_UNIT_BYTES)
