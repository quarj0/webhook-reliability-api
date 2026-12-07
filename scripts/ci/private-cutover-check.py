"""Traffic rehearsal against loopback-only Traefik and synthetic fixtures."""

import hashlib
import hmac
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

base, address = Path(sys.argv[1]), sys.argv[2]
fixture = json.loads((base / "fixture.json").read_text())
routed_host = "cutover.rehearsal.test"
prefix = f"/control/v1/projects/{fixture['project']}"
auth = {"Authorization": f"Bearer {fixture['token']}"}
slots = []
errors = []


def request(path, *, host=routed_host, method="GET", headers=None, data=None, timeout=4):
    client = http.client.HTTPConnection(address, timeout=timeout)
    try:
        client.request(method, path, body=data, headers={"Host": host, **(headers or {})})
        response = client.getresponse()
        content = response.read()
        try:
            parsed = json.loads(content)
        except (ValueError, UnicodeError):
            parsed = {}
        return response.status, response.getheader("X-Rehearsal-Slot"), parsed
    finally:
        client.close()


def routes(active):
    services = {
        color: {"loadBalancer": {"servers": [{"url": f"http://qa-{color}:8000"}]}}
        for color in ("blue", "green")
    }
    middlewares = {
        color: {"headers": {"customResponseHeaders": {"X-Rehearsal-Slot": color}}}
        for color in services
    }
    routers = {
        name: {"rule": f"Host(`{name}.rehearsal.test`)", "service": color, "middlewares": [color]}
        for name, color in (("blue", "blue"), ("green", "green"), ("cutover", active))
    }
    # JSON flow syntax is valid YAML; Traefik only loads YAML/TOML extensions.
    # A temporary file outside the watched directory prevents intermediate reads.
    tmp = base / "next.json"
    config = {"http": {"routers": routers, "services": services, "middlewares": middlewares}}
    tmp.write_text(json.dumps(config))
    os.replace(tmp, base / "traefik" / "routes.yaml")


def wait_ready(slot, host=routed_host):
    last = None
    for _ in range(100):
        try:
            last = request("/ready/", host=host)[:2]
            if last == (200, slot):
                return
        except OSError as exc:
            last = type(exc).__name__
        time.sleep(0.25)
    raise AssertionError(f"{slot} did not become ready through Traefik: {last}")


def signed_event(event_type, count, slot, *, timeout=4):
    body = json.dumps({"type": event_type, "id": str(uuid4()), "data": {"paid": True}},
                      separators=(",", ":")).encode()
    ts = str(int(time.time()))
    key = fixture["signing_secret"].encode()
    digest = hmac.new(key, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    code, served, doc = request(
        f"/ingest/v1/{fixture['source']}/", method="POST", data=body, timeout=timeout,
        headers={"Content-Type": "application/json", "X-Webhook-Timestamp": ts,
                 "X-Webhook-Signature": "sha256=" + digest},
    )
    assert (code, served, doc.get("routed")) == (200, slot, count), (slot, event_type, code, served)


def probe(stop):
    while not stop.is_set():
        try:
            for path, headers in (("/ready/", {}), ("/control/v1/me/", auth)):
                code, served, _ = request(path, headers=headers)
                if code != 200 or served not in ("blue", "green"):
                    errors.append((path, code, served))
                else:
                    slots.append(served)
        except OSError as exc:
            errors.append(type(exc).__name__)
        stop.wait(0.07)


def container(*args):
    subprocess.run(["docker", *args], check=True)


routes("blue")
wait_ready("blue")
# Only warmup before the measurement may wait for cold workers/imports. The
# signed write is attempted once, so an ambiguous response never resends it.
for _ in range(3):
    status, served, _ = request("/control/v1/me/", headers=auth, timeout=12)
    assert (status, served) == (200, "blue"), (status, served)
started = time.monotonic()
signed_event("legacy.created", 1, "blue", timeout=12)
print(f"Cold baseline signed ingest passed ({time.monotonic() - started:.2f}s).")
stop = threading.Event()
thread = threading.Thread(target=probe, args=(stop,), daemon=True)
thread.start()
try:
    container("run", "--rm", "--network", "qa-net", "--env-file", str(base / "app-env"),
              "hookstride-rehearsal:green", "python", "manage.py", "migrate", "--noinput")
    signed_event("legacy.created", 1, "blue")
    container("run", "-d", "--name", "qa-green", "--network", "qa-net", "--env-file",
              str(base / "app-env"), "hookstride-rehearsal:green")
    wait_ready("green", "green.rehearsal.test")
    routes("green")
    wait_ready("green")
    body = {
        "source": fixture["source"],
        "endpoint": fixture["endpoint"],
        "event_pattern": "order.*",
        "conditions": {"mode": "all", "rules": [{"path": "data.paid", "op": "eq", "value": True}]},
    }
    post_headers = {"Content-Type": "application/json", **auth}
    code, served, out = request(prefix + "/incoming/condition-routes/", method="POST",
                                headers=post_headers, data=json.dumps(body))
    assert (code, served) == (201, "green"), (code, served)
    typed_route = out["id"]
    code, served, out = request(
        prefix + "/delivery-preview/", method="POST", headers=post_headers,
        data=json.dumps({"event_type": "order.created", "payload": {"paid": True},
                         "field_map": {}, "payload_format": "raw"}),
    )
    assert (code, served) == (200, "green"), (code, served)
    assert json.loads(out["body"]) == {"paid": True}
    signed_event("order.created", 1, "green")
    signed_event("legacy.created", 1, "green")
    routes("blue")
    wait_ready("blue")
    signed_event("legacy.created", 1, "blue")
    signed_event("order.created", 0, "blue")
    code, served, rows = request(prefix + "/incoming/routes/", host="green.rehearsal.test",
                                 headers=auth)
    assert (code, served) == (200, "green"), (code, served)
    assert any(rule["id"] == typed_route for rule in rows["routes"])
    time.sleep(0.25)
finally:
    stop.set()
    thread.join(timeout=10)
assert not errors, errors[:10]
sequence = [slot for index, slot in enumerate(slots) if index == 0 or slots[index - 1] != slot]
assert sequence == ["blue", "green", "blue"], sequence
print(f"Cutover verified: {len(slots)} successful readiness/profile requests, "
      f"zero errors; {sequence}")
print("Signed routing and preview passed; old app restored with the upgraded schema "
      "and typed rule retained.")
print("No receiver, real credentials, public route or delivery worker was used.")
