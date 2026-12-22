package main

import "time"

// This is observed, applied runtime state, not a configured-policy promise.
// A missing proof is null rather than an inherited/default effective capacity.
type destinationDispatchObservation struct {
	Revision       int64      `json:"policy_revision"`
	Mode           string     `json:"concurrency_mode"`
	ConfiguredCap  int        `json:"configured_max_concurrency"`
	ActivePermits  int        `json:"active_dispatch_permits"`
	RateState      string     `json:"rate_state"`
	RateEligibleAt *time.Time `json:"rate_next_eligible_at"`
}

// These joins use the same project/destination, published handoff, policy
// revision and expiry predicates as reserveManagedDispatch. A read never
// consumes permits, reserves a circuit probe or advances the rate cursor.
// Alias l may be null when recovery information was not requested.
const destinationDispatchReadJoins = `
    LEFT JOIN hookstride_data.destination_delivery_policies pol
      ON (pol.project_id,pol.destination_id)=(l.project_id,l.destination_id)
    LEFT JOIN hookstride_data.destination_delivery config
      ON (config.project_id,config.destination_id)=(l.project_id,l.destination_id)
    CROSS JOIN LATERAL (
      SELECT COALESCE(d.active AND d.transport='http'
             AND p.config_expires_at>p.now_at AND config.expires_at>p.now_at
             AND p.handoff IS NOT NULL
             AND l.policy_handoff::text=p.handoff
             AND l.policy_revision=COALESCE(pol.revision,0)
             AND (pol.revision IS NULL OR pol.handoff_epoch::text=p.handoff),false) exact,
             COALESCE(pol.mode,'adaptive') mode,
             COALESCE(pol.max_concurrency,8) cap,
             CASE WHEN pol.requests IS NOT NULL
                   AND l.rate_interval_us=(pol.period_seconds::bigint*1000000+pol.requests-1)/pol.requests
                   AND l.next_send_at IS NOT NULL
                  THEN l.next_send_at - make_interval(secs=>
                       ((pol.burst-1)*l.rate_interval_us)::double precision/1000000)
             END rate_due
    ) proof
    CROSS JOIN LATERAL (
      SELECT CASE WHEN proof.exact THEN
                 CASE WHEN proof.mode='fixed' THEN proof.cap ELSE LEAST(l.concurrency,proof.cap) END
              WHEN pol.revision IS NULL AND l.policy_handoff IS NULL THEN l.concurrency
              END concurrency,
             CASE WHEN proof.exact THEN jsonb_build_object(
                 'policy_revision', l.policy_revision,
                 'concurrency_mode', proof.mode,
                 'configured_max_concurrency', proof.cap,
                 'active_dispatch_permits', (
                     SELECT count(*) FROM hookstride_data.destination_permits permits
                     WHERE (permits.project_id,permits.destination_id)=(d.project_id,d.id)
                       AND permits.expires_at>p.now_at
                 ),
                 'rate_state', CASE WHEN pol.requests IS NULL THEN 'unlimited'
                     WHEN proof.rate_due IS NULL THEN 'unknown'
                     WHEN proof.rate_due>p.now_at THEN 'blocked' ELSE 'ready' END,
                 'rate_next_eligible_at', CASE WHEN proof.rate_due>p.now_at THEN proof.rate_due END
             ) END evidence
    ) dispatch
`
