# Ops polling group diagnostics (v1)

`GET /internal/operator/delivery/?view=polling&project=<uuid>&destination=<uuid>`
reads a single commissioned Production Go polling destination. Use the
returned opaque group UUID as `after` for the next page. There are at most
20 groups per request. The existing staff assertion and the project's
private dashboard-history identity are required; no public ingress alias
or ordinary API-key authentication is added.

The Go query reads only the authorized active project's active polling
destination. It computes a retained backlog from actual stored positions
above the group's acknowledgement, not cursor subtraction. If there are
more than 1,000 items, the exact backlog is unavailable and the lower bound
is 1,001. Oldest-unacknowledged age is the accepted age of the first retained
item in stream order. Retention floor is a decimal string so JavaScript
does not lose large offsets. Health is `Gap risk` only for a proven gap
between acknowledgement and retention floor; otherwise it is null because
this endpoint cannot infer liveness or a lag SLO. An empty group can have
a retention gap without a retained backlog.

This is a future-ready read path, not polling activation. It does not
change the HTTP-only fence, schema, credentials, stream or consumer records,
or enqueue events. An uncommissioned stream is unavailable, never returned
as an empty healthy stream. It is not a fleet inventory or a report of
exclusive leases.
