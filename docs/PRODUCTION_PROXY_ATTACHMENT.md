# Persistent private ingress attachment in the production controller

The commissioned Coolify reverse proxy named `coolify-proxy` may be recreated
by its ordinary lifecycle; Docker's manual network attachment is then lost.
Only the same owner-reviewed immutable proxy image and exact existing isolated
IPv4 Go ingress bridge can be repaired. This helper has no permission path
for database/worker networks, no network creation/removal, no proxy replace
or container restart, and no arbitrary image or network name.

During the one reviewed root controller installation, use actual read-only
Docker inspection of the existing running `coolify-proxy` and the currently
serving Go ingress (the controller also verifies its exact revision/bridge).
Verify the actual reviewed Traefik image and exact private bridge attachment;
record the owner pin as root-owned mode 0600 in
`/root/.config/hookstride/production-proxy-private-bridge.json`. Its exact
fields are schema_version=1, proxy_name="coolify-proxy", proxy_image_id (the
actual immutable Docker image ID, not tag), network_name
"hookstride-production-go-private", network_id (actual full Docker ID).
Do not copy a synthetic CI pin or assume an image version from a tag.

The candidate and installed no-flag shadow must confirm current exact route,
image and private attachment without mutating anything. The ordinary
`--apply` service under the existing host writer lock can restore a missing
attachment via `docker network connect <exact network ID> <exact container ID>`.
It rechecks the same proxy container, image and network before/after and
requires all existing other endpoint memberships unchanged. It refuses a
recreated or upgraded proxy with a different image ID, a changed/noninternal
bridge, or an existing restricted database/worker network attachment. Such a
legitimate infrastructure upgrade requires a separately reviewed pin refresh;
never broaden this guard to a mutable tag or arbitrary network. A normal
same-image recreation no longer needs an owner manual connect. The helper
does not change public route, permissions, live data, health semantics or the
existing recovery journal; a pending rollout journal continues its original
fail-closed recovery contract.

CI uses an isolated actual representative pinned Traefik image on fresh
GitHub-hosted Docker networks, not the current VPS's image or credentials,
to verify no shadow mutation, exact attachment repair, recreation and
idempotent re-observation. No actual production proxy changes occurred.
