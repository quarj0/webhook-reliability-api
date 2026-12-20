# Ops publication to Better Stack

The private incident and maintenance APIs never publish by themselves. The
staff-only feeds retain the private record and report the latest public
revision acknowledged by Better Stack. Publishing needs a separate explicit
acting-supervisor request and the exact public copy. No private title,
transcript, note, or draft text is used as fallback.

| Path | Request |
| --- | --- |
| POST /internal/operator/incidents/{uuid}/publish/ | `{version,publicTitle,publicMessage,impact}` for the first report (impact: degraded or downtime). Omit `publicTitle` for subsequent updates; use impact `resolved` only after privately resolving the incident. |
| POST /internal/operator/maintenance/{uuid}/publish/ | `{action:"schedule",publicTitle,publicMessage}` on a future private window, or `{action:"complete"}` on an already-published window marked complete after its start. |
| GET either publish path | Latest local attempt state and provider-confirmed revision if available. Refresh after a conflict or disconnect. |

Before dispatch, the API commits a revision-specific attempt fence; repeated
identical confirmed requests return the existing outcome. An unacknowledged,
interrupted, or wrong-scope response never turns into published status, and
a later request cannot resend or override an uncertain attempt. Better Stack's
POST contract does not specify idempotency. Check the actual page/report and
provider dashboard before reconciling an uncertain attempt; the application
does not offer an unsafe “reset and retry” control. No writes notify
subscribers explicitly. This is a moderation boundary, not an incident
synchronizer: reports created separately in Better Stack are not imported by
the write endpoints; see the separate provider feed below.

## Deployment gates

Disabled by default. Choose a **disposable Better Stack status page** and a
dedicated scoped token before any integration validation:

- `HOOKSTRIDE_OPS_STATUS_PUBLISH_ENABLED=false`
- `HOOKSTRIDE_OPS_STATUS_PAGE_ID` (numeric provider page ID)
- `HOOKSTRIDE_OPS_STATUS_TOKEN` (a server-side secret)
- `HOOKSTRIDE_OPS_STATUS_RESOURCES` (JSON object of exact dashboard component
  names mapped to distinct numeric-string provider resource IDs).

Map provider resources by verified page ownership, not by a label guess.
An absent component fails closed. Once a record has a publication history,
subsequent writes cannot change its page/resource pair. Keep private writes
available and the preview UI unchanged until separate signed-in staging
acceptance. No production page changes, credentials, or notifications were
part of this implementation.

Provider contracts: [create report](https://betterstack.com/docs/uptime/api/create-a-new-status-page-report/),
[append status update](https://betterstack.com/docs/uptime/api/create-a-new-status-update/),
and [update maintenance window](https://betterstack.com/docs/uptime/api/update-an-existing-status-page-report/).

## Read-only provider reports

`GET /internal/operator/incidents/provider/?page=1` returns Better Stack
incidents and maintenance in separate bounded arrays, with a numeric next
page when supplied by the provider. `GET .../provider/{providerReference}/`
fetches report details and a bounded set of provider updates. A separately
scoped `HOOKSTRIDE_OPS_STATUS_READ_TOKEN` is required and does not enable
publication. Request destinations and the page are fixed by configuration;
provider pagination URLs are never followed and another status page's
records are rejected. Confirmed local Ops reports are omitted from the
external list to avoid duplicate display. Provider impact is preserved
separately; missing Hookstride severity or investigation status stay null.
Status IDs and updates received from the page stay read-only.

Provider contracts: [list reports](https://betterstack.com/docs/uptime/api/list-existing-reports-on-a-status-page/)
and [get report](https://betterstack.com/docs/uptime/api/get-a-single-status-page-report/).
