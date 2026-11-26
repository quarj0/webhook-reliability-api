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
latest="$(curl --fail --silent --show-error --retry 2 --header "Authorization: Bearer $GH_TOKEN" \
  --header "Accept: application/vnd.github+json" \
  "$GITHUB_API_URL/repos/$GITHUB_REPOSITORY/branches/backend-dev" | jq -er '.commit.sha')"
if [[ "$latest" != "$GITHUB_SHA" ]]; then
  echo "::notice::Skipping stale $target staging commit."
  exit 0
fi

if [[ "$target" == django ]]; then
  uuid=axsrfycxktwbug2rufla5wyh
else
  # Discover Go only within the known Hookstride staging environment.
  if ! uuid="$(curl --fail --silent --show-error --connect-timeout 10 --max-time 30 \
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

app="$(curl --fail --silent --show-error --connect-timeout 10 --max-time 30 "${headers[@]}" "$api/applications/$uuid")"
if ! jq -e --arg uuid "$uuid" --arg file "$compose_file" '
  .uuid == $uuid and .git_branch == "backend-dev" and
  ((.docker_compose_location // "") | ltrimstr("/")) == $file
' <<< "$app" >/dev/null; then
  echo "::error::The target is not the expected $target staging application."
  exit 1
fi
unset app

# Pin the checked SHA so a newer untested push cannot be deployed.
body="$(jq -nc --arg sha "$GITHUB_SHA" '{git_commit_sha:$sha,is_auto_deploy_enabled:false}')"
patched="$(curl --fail --silent --show-error --connect-timeout 10 --max-time 30 --request PATCH \
  "${headers[@]}" --header "Content-Type: application/json" --data "$body" "$api/applications/$uuid")"
jq -e --arg uuid "$uuid" '.uuid == $uuid' <<< "$patched" >/dev/null

response="$(curl --fail --silent --show-error --connect-timeout 10 --max-time 90 --request POST "${headers[@]}" "$api/deploy?uuid=$uuid")"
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
  result="$(curl --fail --silent --show-error --connect-timeout 10 --max-time 30 "${headers[@]}" "$api/deployments/$deployment")"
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
