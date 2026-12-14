#!/usr/bin/env bash
# Manual read-only check on the operator-managed host.
set -euo pipefail
echo "Runner user: $(id -un) (UID $(id -u))"
echo "Architecture: $(uname -m)"
echo "User namespace helpers:"
for item in docker dockerd-rootless-setuptool.sh dockerd-rootless.sh rootlesskit newuidmap newgidmap slirp4netns fuse-overlayfs podman buildah; do
  command -v "$item" || true
done
echo "Installed packaging:"
dpkg-query -W -f='${binary:Package} ${Version}\n' docker.io docker-ce docker-ce-cli docker-ce-rootless-extras docker-compose-plugin uidmap rootlesskit podman dbus-user-session 2>/dev/null || true
echo "Subordinate UID/GID mappings:"
grep '^gha-hookstride:' /etc/subuid || true
grep '^gha-hookstride:' /etc/subgid || true
echo "Runtime directory:"
test -d "/run/user/$(id -u)" && echo "User runtime directory exists" || echo "User runtime directory is absent"
echo "Docker CLI without contacting a daemon:"
docker --version
docker compose version
echo "Rootless Docker socket presence:"
test -S "/run/user/$(id -u)/docker.sock" && echo "Rootless socket exists" || echo "Rootless socket not installed"
echo "Rootless builder preflight finished without changing host state."
