# Bounded fallback field maps

Opt-in Django-only admission via WEBHOOK_PAYLOAD_FALLBACK_ENABLED (default off).
A mapped field may use {"coalesce":["payload.order_id","payload.id"],"default":"unknown"}.
One to four distinct existing source paths, optional scalar default. The first
non-null value wins; missing and explicit null fall through; false, zero and
empty text do not. No nested expressions, scripting, network access or new
data sources. Existing path/count/size/amplification caps remain in force.
New configuration and preview are gated; immutable saved snapshots still
render if admission is disabled. Go does not advertise support.
