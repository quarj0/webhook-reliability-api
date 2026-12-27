#!/usr/bin/env bash
# Disposable GitHub-hosted fixture, no production network, credentials or ports.
set -Eeuo pipefail
umask 077
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted && "${GITHUB_ACTIONS:-}" == true ]]
[[ "${GITHUB_REPOSITORY:-}" == quarj0/webhook-reliability-api ]]
work="$(mktemp -d "$RUNNER_TEMP/public-edge-privacy.XXXXXXXX")"
network="hs-edge-privacy-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
backend=""
proxy=""
cleanup() {
  local status=$?
  trap - EXIT
  if (( status != 0 )); then
    # These exact disposable containers carry no production data or secrets.
    [[ -z "$proxy" ]] || docker logs --tail 30 "$proxy" >&2 || true
    [[ -z "$backend" ]] || docker logs --tail 30 "$backend" >&2 || true
  fi
  [[ -z "$proxy" ]] || docker rm -f "$proxy" >/dev/null 2>&1 || true
  [[ -z "$backend" ]] || docker rm -f "$backend" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
  rm -rf -- "$work"
  exit "$status"
}
trap cleanup EXIT
# Representative maintained Traefik patch release, not an assertion about the
# production host's installed version. Record the actual resolved image digest.
docker pull traefik:v3.8.1@sha256:e7db1d52872c35deece0a5094549bd49ff8f63f940b88b92b9fc6a48a80c729a
docker pull python:3.14.6-slim@sha256:7bec7ddcddeff7975d6ba9b4be7dd6f6b2f55e7491539145e2978f7f97ce9144
docker image inspect --format '{{json .RepoDigests}}' traefik:v3.8.1@sha256:e7db1d52872c35deece0a5094549bd49ff8f63f940b88b92b9fc6a48a80c729a
docker network create --internal "$network" >/dev/null
python3 - "$work/route.yaml" <<'PY'
import json
import sys
from pathlib import Path
sys.path.insert(0, "scripts/ops")
from production_route_transaction import runtime_model
model = runtime_model("hookstride-prod-private-candidate-abc1234", hide_data_plane=True)
http = model["http"]
# Keep the actual Host/path/priority and release/privacy middleware. Replace
# only fixture transport, TLS termination and upstream names; no ACME or
# Docker provider is available on this private disposable network.
for router in http["routers"].values():
    router["entryPoints"] = ["web"]
    router.pop("tls")
    router["middlewares"] = [
        item for item in router["middlewares"] if item != "gzip-no-media@docker"
    ]
for service in http["services"].values():
    service["loadBalancer"]["servers"] = [{"url": "http://fixture-backend:8088"}]
Path(sys.argv[1]).write_text(json.dumps(model))
PY
cat > "$work/backend.py" <<'PY'
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply()

    def do_POST(self):
        self.reply()

    def reply(self):
        ingress = self.path.startswith("/ingest/v2/")
        data = self.path.startswith(("/api/v2/", "/ingest/v2/", "/go/"))
        status = 404 if ingress else (401 if self.path in (
            "/api/v2/events/", "/control/v2/me/",
        ) else 200)
        self.send_response(status)
        if data:
            self.send_header("X-Hookstride-Data-Plane", "go")
        if ingress:
            self.send_header("X-Hookstride-Managed-Ingress", "1")
            self.send_header("X-Hookstride-Native-Setup", "checkout")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_):
        pass

ThreadingHTTPServer(("0.0.0.0", 8088), Handler).serve_forever()
PY
# Synthetic files contain no secrets. The containers deliberately lack
# DAC_OVERRIDE, so make these two read-only bind inputs readable explicitly.
chmod 0444 "$work/backend.py" "$work/route.yaml"
backend="$(docker run -d --network "$network" --network-alias fixture-backend \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  -v "$work/backend.py:/fixture.py:ro" python:3.14.6-slim@sha256:7bec7ddcddeff7975d6ba9b4be7dd6f6b2f55e7491539145e2978f7f97ce9144 python -B /fixture.py)"
proxy="$(docker run -d --network "$network" --network-alias fixture-proxy \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  -v "$work/route.yaml:/route.yaml:ro" traefik:v3.8.1@sha256:e7db1d52872c35deece0a5094549bd49ff8f63f940b88b92b9fc6a48a80c729a \
  --entrypoints.web.address=:8080 --providers.file.filename=/route.yaml --log.level=ERROR)"
docker exec -i "$backend" python -B - <<'PY'
import http.client
import time

def request(host, port, method, path):
    conn = http.client.HTTPConnection(host, port, timeout=2)
    try:
        conn.request(method, path, headers={"Host": "api.hookstride.com"})
        response = conn.getresponse()
        headers = response.getheaders()
        response.read()
        return response.status, headers
    finally:
        conn.close()

def values(headers, name):
    return [value for key, value in headers if key.lower() == name.lower()]

for _ in range(60):
    try:
        status, headers = request("fixture-proxy", 8080, "GET", "/api/v2/health/")
        if status == 200 and values(headers, "X-Hookstride-API-Release") == ["abc1234"]:
            break
    except (OSError, http.client.HTTPException):
        pass
    time.sleep(.5)
else:
    raise SystemExit("Disposable Traefik route not ready")

for method, path, expected in (
    ("GET", "/api/v2/health/", 200),
    ("GET", "/api/v2/events/", 401),
    ("POST", "/ingest/v2/00000000-0000-0000-0000-000000000000/", 404),
    ("GET", "/go/health/", 200),
    ("GET", "/ready/", 200),
    ("GET", "/control/v2/me/", 401),
):
    status, edge = request("fixture-proxy", 8080, method, path)
    direct_status, direct = request("fixture-backend", 8088, method, path)
    assert status == direct_status == expected
    assert values(edge, "X-Hookstride-API-Release") == ["abc1234"]
    assert not values(edge, "X-Hookstride-Data-Plane")
    assert values(edge, "Cache-Control") == ["no-store"]
    if path.startswith(("/api/v2/", "/ingest/v2/", "/go/")):
        assert values(direct, "X-Hookstride-Data-Plane") == ["go"]
    if path.startswith("/ingest/v2/"):
        assert values(edge, "X-Hookstride-Managed-Ingress") == ["1"]
        assert values(edge, "X-Hookstride-Native-Setup") == ["checkout"]
print("PASS: actual Traefik strips only external implementation marker, keeps release/capability headers and statuses")
PY
