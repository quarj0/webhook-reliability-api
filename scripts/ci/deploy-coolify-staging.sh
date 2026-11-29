#!/usr/bin/env bash
set -euo pipefail

api=https://coolify.hookstride.com/api/v1
case "${1:-}" in
  django) compose_file=docker-compose.coolify.staging.yml ;;
  go) compose_file=docker-compose.go-staging.yml ;;
  *) echo "::error::Expected a Django or Go staging target."; exit 1 ;;
esac
target="$1"

if [[ -z "${COOLIFY_STAGING_TOKEN:-}" ]]; then
  echo "::error::Set COOLIFY_STAGING_TOKEN in the staging environment."
  exit 1
fi

headers=(--header "Authorization: Bearer $COOLIFY_STAGING_TOKEN" --header "Accept: application/json")
read_headers=("${headers[@]}")
if [[ "$target" == go && -n "${COOLIFY_GO_STAGING_READ_TOKEN:-}" ]]; then
  read_headers=(--header "Authorization: Bearer $COOLIFY_GO_STAGING_READ_TOKEN" --header "Accept: application/json")
fi
# Retry read-only requests after transient transport or HTTP failures. Log the
# operation name without printing API responses or credentials.
read_api() (
  local operation="$1"
  shift
  local response_file
  response_file="$(mktemp)" || exit 1
  trap 'rm -f -- "$response_file"' EXIT
  if ! curl --fail --silent --show-error --connect-timeout 10 --max-time 30 \
    --retry 2 --retry-max-time 65 --output "$response_file" "$@"; then
    echo "::error::$target staging deployment could not $operation." >&2
    exit 1
  fi
  cat -- "$response_file"
)
latest_backend_revision() {
  read_api "verify the backend-dev revision" --header "Authorization: Bearer $GH_TOKEN" \
    --header "Accept: application/vnd.github+json" \
    "$GITHUB_API_URL/repos/$GITHUB_REPOSITORY/branches/backend-dev" | jq -er '.commit.sha'
}
latest="$(latest_backend_revision)"
if [[ "$latest" != "$GITHUB_SHA" ]]; then
  echo "::notice::Skipping stale $target staging commit."
  exit 0
fi

if [[ "$target" == django ]]; then
  uuid=axsrfycxktwbug2rufla5wyh
else
  # Discover Go only within the known Hookstride staging environment.
  if ! uuid="$(read_api "discover the staging application" \
    "${headers[@]}" "$api/projects/2dg3czjuhrvuydxhyg74f0qp/staging" |
    jq -er --arg file "$compose_file" '
      select(.name == "staging") |
      [.applications[] | select(.git_branch == "backend-dev" and
        ((.docker_compose_location // "") | ltrimstr("/")) == $file) | .uuid] |
      select(length == 1) | .[0]
    ')"; then
    echo "::error::Could not find exactly one Go app in Hookstride staging. Check the staging token scope and Compose path."
    exit 1
  fi
fi

if [[ ! "$uuid" =~ ^[A-Za-z0-9_-]+$ ]]; then
  echo "::error::Invalid $target staging application UUID."
  exit 1
fi

app="$(read_api "read the application configuration" "${read_headers[@]}" "$api/applications/$uuid")"
if ! jq -e --arg uuid "$uuid" --arg file "$compose_file" '
  .uuid == $uuid and .git_branch == "backend-dev" and
  ((.docker_compose_location // "") | ltrimstr("/")) == $file
' <<< "$app" >/dev/null; then
  echo "::error::The target is not the expected $target staging application."
  exit 1
fi
# Pin the checked SHA so a newer untested push cannot be deployed.
body="$(jq -nc --arg sha "$GITHUB_SHA" '{git_commit_sha:$sha,is_auto_deploy_enabled:false}')"
if [[ "$target" == go ]]; then
  # Coolify injects the resource network even for services with explicit bridges.
  go_start="docker compose --project-name $uuid up -d && sh deploy/egress/enforce_worker_isolation.sh $uuid --repair go"
  if ! jq -e 'has("docker_compose_custom_start_command")' <<< "$app" >/dev/null; then
    echo "::error::Coolify hides the Go custom start command. Set COOLIFY_GO_STAGING_READ_TOKEN with read:sensitive access to the Go staging app."
    exit 1
  fi
  current_start="$(jq -r '.docker_compose_custom_start_command // ""' <<< "$app")"
  if [[ -n "$current_start" && "$current_start" != "$go_start" ]]; then
    echo "::error::The Go staging app has a different custom start command. Reconcile it with the worker isolation hook."
    exit 1
  fi
  body="$(jq -c --arg start "$go_start" '. + {docker_compose_custom_start_command:$start}' <<< "$body")"
fi
unset app
pin_timed_out=false
if patched="$(curl --fail --silent --show-error --connect-timeout 10 --max-time 30 --request PATCH \
  "${headers[@]}" --header "Content-Type: application/json" --data "$body" "$api/applications/$uuid")"; then
  jq -e --arg uuid "$uuid" '.uuid == $uuid' <<< "$patched" >/dev/null
else
  patch_status=$?
  if [[ "$target" != go || "$patch_status" != 28 ]]; then
    echo "::error::Could not confirm the $target staging revision pin."
    exit 1
  fi
  pin_timed_out=true
fi
if [[ "$target" == go ]]; then
  app="$(read_api "verify the saved application configuration" \
    "${read_headers[@]}" "$api/applications/$uuid")"
  jq -e --arg start "$go_start" '.docker_compose_custom_start_command == $start' <<< "$app" >/dev/null || {
    echo "::error::Coolify did not save the Go worker isolation hook."
    exit 1
  }
  if [[ "$pin_timed_out" == true ]]; then
    # The request can have committed even if curl saw no response. Require
    # the full saved state before proceeding and never replay the mutation.
    if ! jq -e --arg uuid "$uuid" --arg file "$compose_file" --arg sha "$GITHUB_SHA" '
      .uuid == $uuid and .git_branch == "backend-dev" and
      ((.docker_compose_location // "") | ltrimstr("/")) == $file and
      .git_commit_sha == $sha and .settings.is_auto_deploy_enabled == false
    ' <<< "$app" >/dev/null; then
      echo "::error::Could not confirm the Go staging revision after the pin request timed out."
      exit 1
    fi
    echo "::notice::Verified the saved Go staging revision after the pin request timed out."
  fi
  unset app
fi

latest="$(latest_backend_revision)"
if [[ "$latest" != "$GITHUB_SHA" ]]; then
  echo "::notice::Skipping stale $target staging commit before deployment."
  exit 0
fi
if ! response="$(curl --fail --silent --show-error --connect-timeout 10 --max-time 90 --request POST "${headers[@]}" "$api/deploy?uuid=$uuid")"; then
  echo "::error::Could not confirm the $target staging deployment trigger. Check Coolify before retrying."
  exit 1
fi
deployment="$(jq -er --arg uuid "$uuid" '
  [.deployments[] | select(.resource_uuid == $uuid) | .deployment_uuid] |
  if length == 1 then .[0] else error("Expected one staging deployment") end
' <<< "$response")"
if [[ ! "$deployment" =~ ^[A-Za-z0-9_-]+$ ]]; then
  echo "::error::Invalid $target staging deployment UUID."
  exit 1
fi
echo "$target staging deployment queued for $GITHUB_SHA."

for attempt in $(seq 1 100); do
  result="$(read_api "poll the deployment status" "${headers[@]}" "$api/deployments/$deployment")"
  status="$(jq -er '.status' <<< "$result")"
  case "$status" in
    finished)
      if ! jq -e --arg sha "$GITHUB_SHA" '.commit == $sha' <<< "$result" >/dev/null; then
        echo "::error::Coolify deployed a different revision for $target staging."
        exit 1
      fi
      echo "Coolify completed $target staging deployment for $GITHUB_SHA."
      exit 0
      ;;
    failed|error|cancelled*) echo "::error::Coolify $target staging deployment failed or was cancelled."; exit 1 ;;
  esac
  unset result
  sleep 15
done
echo "::error::Coolify did not confirm $target staging deployment completion."
exit 1
