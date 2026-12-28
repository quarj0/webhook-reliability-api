#!/usr/bin/env bash
set -euo pipefail

api=https://coolify.hookstride.com/api/v1
case "${1:-}" in
  django) compose_file=docker-compose.coolify.staging.yml ;;
  go) compose_file=docker-compose.go-staging.yml ;;
  *) echo "::error::Expected a Django or Go staging target."; exit 1 ;;
esac
target="$1"
django_uuid=axsrfycxktwbug2rufla5wyh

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
classifier="$(dirname -- "${BASH_SOURCE[0]}")/classify-staging-deploy.py"
verify_django_pair() {
  # The same serialized native job supplies this receipt only after actual
  # Django success. Reobserve both the deployment and expected current pin;
  # a superseding or externally changed Django app must never authorize Go.
  local receipt app
  if [[ "${STAGING_PAIR_DJANGO_REVISION:-}" != "$GITHUB_SHA" ||
        ! "${STAGING_PAIR_DJANGO_DEPLOYMENT:-}" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "::error::Go requires the exact successful Django staging pair receipt."
    exit 1
  fi
  receipt="$(read_api "verify the paired Django deployment" "${headers[@]}" \
    "$api/deployments/$STAGING_PAIR_DJANGO_DEPLOYMENT")"
  app="$(read_api "verify the paired Django application pin" "${headers[@]}" \
    "$api/applications/$django_uuid")"
  if ! jq -e --arg sha "$GITHUB_SHA" '.status == "finished" and .commit == $sha' \
    <<< "$receipt" >/dev/null ||
     ! jq -e --arg sha "$GITHUB_SHA" --arg uuid "$django_uuid" '
       .uuid == $uuid and .git_branch == "backend-dev" and .git_commit_sha == $sha and
       .settings.is_auto_deploy_enabled == false and
       ((.docker_compose_location // "") | ltrimstr("/")) == "docker-compose.coolify.staging.yml"
     ' <<< "$app" >/dev/null; then
    echo "::error::The exact successful Django staging pair could not be reverified."
    exit 1
  fi
}

check_pair_candidate() {
  local candidate_status
  candidate_status="$(python3 "$classifier" approve-candidate)"
  if [[ "$target" == django ]]; then
    if [[ "$candidate_status" == superseded ]]; then
      echo "::notice::Skipping stale django staging commit before deployment."
      exit 0
    fi
    [[ "$candidate_status" == current ]]
  else
    [[ "$candidate_status" == current || "$candidate_status" == superseded ]]
    verify_django_pair
    if [[ "$candidate_status" == superseded ]]; then
      echo "::notice::Completing already-started exact staging pair before the newer candidate."
    fi
  fi
}

if [[ "$target" == django && -z "${GITHUB_OUTPUT:-}" ]]; then
  echo "::error::Django staging deployment requires an output receipt path."
  exit 1
fi
check_pair_candidate

# Both provider queues are scoped to these exact staging apps. The documented
# per-app list is paginated: a partial page is not proof of an idle queue.
if ! go_uuid="$(read_api "discover the Go staging application" \
  "${headers[@]}" "$api/projects/2dg3czjuhrvuydxhyg74f0qp/staging" |
  jq -er '
    select(.name == "staging") |
    [.applications[] | select(.git_branch == "backend-dev" and
      ((.docker_compose_location // "") | ltrimstr("/")) == "docker-compose.go-staging.yml") | .uuid] |
    select(length == 1) | .[0]
  ')"; then
  echo "::error::Could not find exactly one Go app in Hookstride staging."
  exit 1
fi
if [[ ! "$go_uuid" =~ ^[A-Za-z0-9_-]+$ || "$go_uuid" == "$django_uuid" ]]; then
  echo "::error::Invalid Go staging application UUID."
  exit 1
fi

require_idle_staging_app() {
  local resource="$1" offset=0 count=-1 page total length id
  local -A seen=()
  while (( offset <= 5000 )); do
    page="$(read_api "read scoped staging deployment status" "${headers[@]}" \
      "$api/deployments/applications/$resource?skip=$offset&take=100")"
    if ! jq -e '
      (.count | type == "number" and . >= 0 and . <= 5000 and floor == .) and
      (.deployments | type == "array") and
      all(.deployments[]; (.deployment_uuid | type == "string" and test("^[A-Za-z0-9_-]+$")) and
        (.status | IN("finished", "failed", "cancelled-by-user", "skipped")))
    ' <<< "$page" >/dev/null; then
      echo "::error::A prior staging provider deployment is active or its terminal state is unverified."
      exit 1
    fi
    total="$(jq -r '.count' <<< "$page")"
    length="$(jq -r '.deployments | length' <<< "$page")"
    if (( count < 0 )); then count="$total"; fi
    if (( total != count || length != (count-offset < 100 ? count-offset : 100) )); then
      echo "::error::Scoped staging deployment history changed or is incomplete."
      exit 1
    fi
    # The API history can contain private logs/configuration; retain only UUIDs.
    while IFS= read -r id; do
      if [[ -v "seen[$id]" ]]; then
        echo "::error::Scoped staging deployment history contains duplicate pages."
        exit 1
      fi
      seen[$id]=1
    done < <(jq -r '.deployments[].deployment_uuid' <<< "$page")
    unset page
    offset=$((offset + length))
    if (( offset == count )); then return 0; fi
  done
  echo "::error::Scoped staging deployment history exceeds the verified bound."
  exit 1
}

require_idle_staging_pair() {
  require_idle_staging_app "$django_uuid"
  require_idle_staging_app "$go_uuid"
}

require_idle_staging_pair
if [[ "$target" == django ]]; then
  uuid="$django_uuid"
else
  uuid="$go_uuid"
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
check_pair_candidate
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
verify_saved_pin() {
  local app
  app="$(read_api "verify the saved exact application configuration" \
    "${read_headers[@]}" "$api/applications/$uuid")"
  if ! jq -e --arg uuid "$uuid" --arg file "$compose_file" --arg sha "$GITHUB_SHA" '
    .uuid == $uuid and .git_branch == "backend-dev" and
    ((.docker_compose_location // "") | ltrimstr("/")) == $file and
    .git_commit_sha == $sha and .settings.is_auto_deploy_enabled == false
  ' <<< "$app" >/dev/null; then
    if [[ "$pin_timed_out" == true ]]; then
      echo "::error::Could not confirm the Go staging revision after the pin request timed out."
    else
      echo "::error::Coolify did not save the exact $target staging revision and disabled auto deploy."
    fi
    exit 1
  fi
  if [[ "$target" == go ]] &&
     ! jq -e --arg start "$go_start" '.docker_compose_custom_start_command == $start' \
       <<< "$app" >/dev/null; then
    echo "::error::Coolify did not save the Go worker isolation hook."
    exit 1
  fi
  if [[ "$pin_timed_out" == true ]]; then
    # The request may have committed despite its lost response. Never replay it.
    echo "::notice::Verified the saved Go staging revision after the pin request timed out."
  fi
}

# The queue may take several read-only pages. Reobserve the saved exact pin
# after those reads and perform the last freshness/pair guard before POST.
require_idle_staging_pair
verify_saved_pin
check_pair_candidate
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
      if [[ "$target" == django ]]; then
        printf 'revision=%s\ndeployment=%s\n' "$GITHUB_SHA" "$deployment" >> "$GITHUB_OUTPUT"
      fi
      exit 0
      ;;
    failed|error|cancelled*) echo "::error::Coolify $target staging deployment failed or was cancelled."; exit 1 ;;
  esac
  unset result
  sleep 15
done
echo "::error::Coolify did not confirm $target staging deployment completion."
exit 1
