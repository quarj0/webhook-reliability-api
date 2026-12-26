#!/usr/bin/env bash
# Deliberately one incident only; never run on a deployment host.
set -Eeuo pipefail
set +x
test "${1:-}" = recover-exact-partial-scratch-marker-only
test "${2:-}" = owner-reviewed-private-granular-access
test "${3:-}" = 78ba77c7623fb81450b712bd817474b2a7e7926b
test "${4:-}" = 65710642f8e2821c20c8d7652a41df6fb892ccb9
test -z "${DOCKER_HOST:-}"
test "$(docker context show)" = default
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
env -i PATH="$PATH" HOME="$HOME" DOCKER_CONFIG="$tmp/registry" bash -s <<'LOCAL'
set -Eeuo pipefail
set +x
test "$(gh api user --jq .login)" = quarj0
source=quarj0/webhook-reliability-api
control=quarj0/hookstride-private-release-control
endpoint=users/quarj0/packages/container/hookstride-production-django-legacy-bridge
package=ghcr.io/quarj0/hookstride-production-django-legacy-bridge
partial_id=1847611225
partial_digest=sha256:80a9c2aa41d1f4b8e3731fe5dcc3352b3e1d9338eeb8786247cf236474888af8
work=$(mktemp -d)
trap 'rm -rf -- "$work" "$DOCKER_CONFIG"' EXIT
test ! -e "$DOCKER_CONFIG"
install -d -m0700 "$DOCKER_CONFIG"

verify_repos() {
    test "$(gh api "repos/$control/git/ref/heads/main" --jq .object.sha)" = 65710642f8e2821c20c8d7652a41df6fb892ccb9
    test "$(gh api "repos/$source/git/ref/heads/main" --jq .object.sha)" = 78ba77c7623fb81450b712bd817474b2a7e7926b
    gh api "repos/$control" | jq -e '.full_name == "quarj0/hookstride-private-release-control" and .private == true and .visibility == "private" and .fork == false' >/dev/null
    gh api "repos/$source" | jq -e '.full_name == "quarj0/webhook-reliability-api" and .private == false and .visibility == "public"' >/dev/null
}
verify_metadata() {
    gh api "$endpoint" | jq -e --argjson n "$1" '.name == "hookstride-production-django-legacy-bridge" and .visibility == "private" and .repository.full_name == "quarj0/hookstride-private-release-control" and .repository.private == true and .version_count == $n' >/dev/null
}
versions() {
    # Older gh supports --paginate but not --slurp. jq collects complete
    # JSON pages itself. Empty, malformed, non-array or failed pagination
    # is not a successful inventory (pipefail is set above).
    gh api --paginate "$endpoint/versions?per_page=100" | jq -es '
        if length == 0 or any(.[]; type != "array") then error("invalid pages")
        else add | map({id,name,tags:.metadata.container.tags}) | sort_by(.id)
        end
    '
}
verify_before() {
    verify_repos
    verify_metadata 1
    versions | jq -e --argjson id "$partial_id" --arg digest "$partial_digest" '. == [{id:$id,name:$digest,tags:[]}]' >/dev/null
}
verify_before
mkdir "$work/context"
cat >"$work/context/Dockerfile" <<'DOCKERFILE'
FROM scratch
LABEL org.opencontainers.image.source="https://github.com/quarj0/hookstride-private-release-control"
LABEL io.hookstride.purpose="empty-package-initialization-not-deployable"
COPY marker /PACKAGE_INITIALIZATION_ONLY
DOCKERFILE
tag="initialize-$(date +%s)-$(python3 -c 'import secrets; print(secrets.randbelow(10**24))')"
[[ "$tag" =~ ^initialize-[0-9]+-[0-9]+$ ]]
printf '%s\n' "Non-runtime marker only. $tag" >"$work/context/marker"
# This incident-specific non-runtime marker intentionally avoids a secondary
# attestation index. No change to runtime provenance requirements.
docker build --network=none --pull=false --platform linux/amd64 --provenance=false --sbom=false --tag "$package:$tag" "$work/context"
gh auth token | docker login ghcr.io --username quarj0 --password-stdin >/dev/null
# Recheck immediately before push. Random tag + unique contents; no existing
# tag/manifest reused. Concurrent external mutations can only be detected, not
# physically locked by this API. Owner must ensure exclusive registry access.
verify_before
echo "Attempting scratch-only tag: $tag"
docker push "$package:$tag" | tee "$work/push"
digest=$(sed -nE 's/^.*digest: (sha256:[0-9a-f]{64}) size: [0-9]+$/\1/p' "$work/push")
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
test "$digest" != "$partial_digest"
verify_after() {
    verify_repos
    verify_metadata 2
    versions | jq -e --argjson id "$partial_id" --arg prior "$partial_digest" --arg digest "$digest" --arg tag "$tag" '
      length == 2 and
      (map(select(.id == $id and .name == $prior and .tags == [])) | length == 1) and
      (map(select(.id != $id and .name == $digest and .tags == [$tag])) | length == 1)
    ' >/dev/null
}
verify_after
# The server's actual tag must be a plain one-platform image manifest, not an
# index or attestation. Confirm digest and config/one data layer.
docker buildx imagetools inspect "$package:$tag" --format '{{json .Manifest}}' | jq -e --arg digest "$digest" '.digest == $digest and (.mediaType == "application/vnd.oci.image.manifest.v1+json" or .mediaType == "application/vnd.docker.distribution.manifest.v2+json")' >/dev/null
docker buildx imagetools inspect "$package@$digest" --raw | jq -e '(.config.digest | test("^sha256:[a-f0-9]{64}$")) and (.layers | length == 1) and (.manifests == null)' >/dev/null
docker logout ghcr.io >/dev/null
auth_status=$(curl -q --proto '=https' --silent --show-error --max-time 20 --noproxy '*' --output "$work/token" --write-out '%{http_code}' --get 'https://ghcr.io/token' --data-urlencode 'service=ghcr.io' --data-urlencode 'scope=repository:quarj0/hookstride-production-django-legacy-bridge:pull')
if test "$auth_status" = 200; then
    anonymous_token=$(jq -er '.token | select(type == "string" and length > 0)' "$work/token")
    status=$(curl -q --proto '=https' --silent --show-error --max-time 20 --noproxy '*' --output "$work/response" --write-out '%{http_code}' --header "Authorization: Bearer $anonymous_token" --header 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' "https://ghcr.io/v2/quarj0/hookstride-production-django-legacy-bridge/manifests/$tag")
    unset anonymous_token
    [[ "$status" = 401 || "$status" = 403 ]]
else
    [[ "$auth_status" = 401 || "$auth_status" = 403 ]]
fi
verify_after
echo "PASS: exact prior untagged version preserved; private scratch marker $tag $digest; anonymous access denied"
echo "No runtime publication or deployment authority."
LOCAL
