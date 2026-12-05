# Private destination URL checks

The dashboard authorizes checks by project membership (developer or stronger) and applies the existing per-user throttle. A check issues a single HTTPS HEAD through the isolated probe's filtering proxy. It follows no redirects, sends no receiver or user credentials, and creates no event. A HEAD result does not prove that the receiver will accept a signed POST.

The original pilot still checks through its own scoped dashboard token. Eligible non-pilot users delegate manual checks with a separate private service credential. It does not authorize history, delivery writes, or dashboard sign-in. Never reuse a project's dashboard token as the service credential.

For a staging rollout, deploy matching Django and Go probe images and provision the same random `whprobe_` token (followed by 64 lowercase hexadecimal characters) as `HOOKSTRIDE_GO_DESTINATION_PROBE_SERVICE_TOKEN` in those two services only. The staged Compose files keep the private dashboard network and filtered egress; no production defaults change. Missing credentials and older/mismatched services never fall back to a direct connection. Do not expose the delegated endpoint publicly.

Delegation does not add a synchronous reachability requirement to create or edit a destination outside the existing Go pilot.
