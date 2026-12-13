#!/usr/bin/env bash
# Use only the private rootless daemon started by rootless-docker.sh.
set -Eeuo pipefail
fixture_dir="$1"
sdk="$2"
java_version="$3"
if [[ "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]; then
  [[ "$fixture_dir" == "$RUNNER_TEMP"/hsd.* && "$DOCKER_HOST" == unix:///var/run/docker.sock ]] || exit 1
  docker -H "$DOCKER_HOST" info >/dev/null
elif [[ "$(id -un)" != gha-hookstride-ci || "$fixture_dir" != "$RUNNER_TEMP"/hsd.* ||
      "$DOCKER_HOST" != unix:///tmp/hsd.*/run/docker.sock ||
      "$(docker -H "$DOCKER_HOST" info --format '{{.DockerRootDir}}')" != "$fixture_dir/data" ||
      "$(docker -H "$DOCKER_HOST" info --format '{{json .SecurityOptions}}')" != *rootless* ]]; then
  echo 'Refusing SDK checks without the verified private daemon.' >&2
  exit 1
fi
network=none
case "$sdk" in
  cpp) packages='g++ make cmake libcurl4-openssl-dev libssl-dev nlohmann-json3-dev' ;;
  php) packages='php-cli php-curl composer' ;;
  ruby) packages='ruby ruby-dev' ;;
  java)
    case "$java_version" in 17|21) ;; *) exit 2 ;; esac
    packages="openjdk-$java_version-jdk-headless maven"
    # Maven resolves the checked-in dependencies and plugins from public repos.
    # No host/runner home, sockets, credentials or ports are mounted or passed.
    network=bridge
    ;;
  *) echo 'Unknown SDK fixture.' >&2; exit 2 ;;
esac
context="$fixture_dir/sdk-image"
mkdir -m 700 "$context"
cat >"$context/Dockerfile" <<'DOCKER'
FROM ubuntu:24.04
ARG FIXTURE_PACKAGES
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y \
      ca-certificates openssl python3 $FIXTURE_PACKAGES && \
    rm -rf /var/lib/apt/lists/*
WORKDIR /work
DOCKER
image="hookstride-sdk-check:$sdk"
docker -H "$DOCKER_HOST" build --build-arg "FIXTURE_PACKAGES=$packages" -t "$image" "$context"
# Export only the reviewed SDK and test program, not a mounted checkout or .git.
git archive HEAD "sdk/$sdk" scripts/ci/sdk-native-contracts.sh |
  docker -H "$DOCKER_HOST" run --rm -i --network "$network" \
    --cap-drop ALL --security-opt no-new-privileges \
    "$image" bash -ec 'tar --no-same-owner -xf -; exec bash scripts/ci/sdk-native-contracts.sh "$@"' \
    -- "$sdk" "$java_version"
