# Private destination URL checks

The dashboard authorizes checks by project membership (developer or stronger)
and applies the existing per-user throttle. A check makes a single HTTPS HEAD
on port 443 through a filtering proxy, follows no redirects, and sends no
receiver or user credentials. It creates no event. A HEAD result does not prove
that a receiver accepts a signed POST.

The original Go delivery pilot retains its scoped Go probe and existing
save validation. Other projects can check URLs through the app's existing
Celery worker and filtered webhook egress proxy. This check is optional and
does not make a successful HEAD a requirement for saving a destination.
Deploy the API and worker together; they already share the Django secret
used to encrypt the short-lived task payload. This path needs no project
setting, extra service token, or public Go ingress. If filtered egress
and private Go delegation are both absent, never connect directly.

Deployments that already have the private Go probe and no worker egress can
retain delegated checks. Only those deployments need matching dedicated
`whprobe_` credentials in the API and Go probe. Do not expose the Go delegated
endpoint publicly or reuse a project history token.
