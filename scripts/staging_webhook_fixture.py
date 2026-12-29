#!/usr/bin/env python3
"""Root operator setup for one temporary staging webhook receiver; no API slot edits."""

import argparse
import fcntl
import getpass
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scripts import staging_api_release as slots
from scripts import staging_traefik_release as public
from scripts import staging_webhook_receiver as receiver

FIXTURE = "hookstride-staging-beta-fixture"
STATE = slots.STATE / "beta-receiver"
ROUTE = public.DIRECTORY / (FIXTURE + ".yaml")
UID = 24081
LABEL = "hookstride.staging.beta-fixture"


def route_config(run, tls):
    path = "/_hookstride_fixture/" + run
    return json.dumps({"http": {
        "routers": {FIXTURE: {
            "rule": f"Host(`{slots.HOST}`) && Path(`{path}`)",
            "priority": 1500,
            "entryPoints": ["https"],
            "tls": tls,
            "service": FIXTURE,
            "middlewares": [FIXTURE],
        }},
        "services": {FIXTURE: {"loadBalancer": {
            "passHostHeader": True,
            "servers": [{"url": f"http://{FIXTURE}:8000"}],
        }}},
        "middlewares": {FIXTURE: {"rateLimit": {"average": 10, "burst": 16}}},
    }}, sort_keys=True) + "\n"


def root_private(path):
    info = path.lstat()
    slots.require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o077,
                  "Expected a private root-owned staging state directory.")


def owned_container(run):
    data = slots.inspect("container", FIXTURE)
    slots.require((data["Config"].get("Labels") or {}).get(LABEL) == run,
                  "Container does not belong to this fixture.")
    return data


def meta():
    root_private(STATE)
    cfg = json.loads((STATE / "run.json").read_text())
    slots.require(receiver.RUN.fullmatch(cfg["run"]) is not None
                  and type(cfg["expires"]) is int, "Invalid fixture metadata.")
    return cfg


def prepare_mounts(state):
    config = state / "config"
    config.mkdir(mode=0o750)
    os.chown(config, 0, UID)
    # main uses umask 077; chmod is necessary for the container group to traverse the mount.
    config.chmod(0o750)
    journal = state / "journal"
    journal.mkdir(mode=0o700)
    os.chown(journal, UID, UID)
    return config, journal


def wait_for_receiver(check, *, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + 60
    while (remaining := deadline - clock()) > 0:
        try:
            check(min(10, remaining))
            return
        except (slots.ReleaseError, subprocess.TimeoutExpired):
            remaining = deadline - clock()
            if remaining > 0:
                sleep(min(0.5, remaining))
    raise slots.ReleaseError("Fixture private health check did not pass within 60 seconds.")


def archive_incomplete_state():
    root_private(STATE)
    for path in (STATE / "config/binding.json", STATE / "journal/receipts.jsonl"):
        slots.require(not os.path.lexists(path), "Fixture has a binding or receipts; stop.")
    backup = STATE.with_name("beta-receiver-incomplete-" + secrets.token_hex(8))
    slots.require(not os.path.lexists(backup), "Backup path occupied; stop.")
    STATE.rename(backup)


def setup(tls, *, retry_incomplete=False):
    no_pending = not any(
        path.exists() for path in (public.JOURNAL, slots.STATE / "proxy/cutover.pending.json")
    )
    slots.require(public.read_route(public.ROUTE) is None and no_pending,
                  "Use the original staging route and resolve any journal before setup.")
    slots.require(public.read_route(ROUTE) is None, "Fixture route already exists.")
    slots.require(not slots.docker("ps", "-a", "--filter", f"name={FIXTURE}", "-q").strip(),
                  "Fixture container already exists.")
    if retry_incomplete and os.path.lexists(STATE):
        archive_incomplete_state()
    slots.require(not os.path.lexists(STATE), "Fixture state already exists.")
    slots.check_slot("blue")
    blue = slots.inspect("container", slots.slot_name("blue"))
    image = blue["Image"]
    slots.require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Unexpected staging image ID.")
    run = secrets.token_hex(12)
    STATE.mkdir(mode=0o700)
    config, journal = prepare_mounts(STATE)
    (STATE / "run.json").write_text(json.dumps({"run": run, "expires": int(time.time()) + 7200}))
    source = STATE / "receiver.py"
    source.write_bytes(Path(receiver.__file__).read_bytes())
    source.chmod(0o444)
    route = route_config(run, tls)
    try:
        slots.docker(
            "run", "--detach", "--pull=never", "--name", FIXTURE, "--label", f"{LABEL}={run}",
            "--network", slots.PROJECT, "--network-alias", FIXTURE, "--user", f"{UID}:{UID}",
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=32", "--memory=96m", "--cpus=0.25", "--log-driver=none",
            "-e", f"HOOKSTRIDE_FIXTURE_RUN={run}",
            "-v", f"{source}:/fixture/receiver.py:ro",
            "-v", f"{config}:/fixture/config:ro",
            "-v", f"{journal}:/fixture/journal:rw",
            "--entrypoint", "python", image, "-B", "/fixture/receiver.py",
        )
        path = "/_hookstride_fixture/" + run
        code = (
            "import http.client, os; "
            "assert os.getuid() == 24081; "
            "assert os.access('/fixture/config', os.X_OK); "
            "assert os.access('/fixture/journal', os.W_OK); "
            "c=http.client.HTTPConnection('127.0.0.1',8000,timeout=2); "
            f"c.request('HEAD',{path!r},headers={{'Host': {slots.HOST!r}}}); "
            "assert c.getresponse().status == 204"
        )
        wait_for_receiver(
            lambda timeout: slots.docker("exec", FIXTURE, "python", "-c", code, timeout=timeout)
        )
        public.write_route(ROUTE, route)
        opener = public.urllib.request.build_opener(
            public.urllib.request.ProxyHandler({}), public.NoRedirect()
        )
        request = public.urllib.request.Request(f"https://{slots.HOST}{path}", method="HEAD")
        for _ in range(7):
            try:
                with opener.open(request, timeout=5) as response:
                    no_store = response.headers.get("Cache-Control") == "no-store"
                    if response.status == 204 and no_store:
                        break
            except (public.URLError, OSError):
                pass
            time.sleep(0.5)
        else:
            raise slots.ReleaseError("Fixture did not answer its public staging health check.")
    except (Exception, KeyboardInterrupt):
        if public.read_route(ROUTE) == route:
            public.write_route(ROUTE, None)
        try:
            owned_container(run)
        except slots.ReleaseError:
            # Do not remove a resource unless we can reestablish its identity.
            pass
        else:
            slots.docker("rm", "-f", FIXTURE)
        raise
    print(f"Destination URL: https://{slots.HOST}{path}")
    print(f"Fixture run: {run}. Expires in two hours. No delivery accepted until bound.")


def bind():
    cfg = meta()
    slots.require(time.time() < cfg["expires"], "Fixture expired; create a fresh one.")
    owned_container(cfg["run"])
    slots.require(sys.stdin.isatty(), "Use a private interactive VPS session for the secret.")
    dest = input("Staging destination ID: ").strip().lower()
    slots.require(receiver.UUID.fullmatch(dest) is not None, "Destination ID must be a UUID.")
    key = getpass.getpass("Destination signing secret (hidden): ")
    slots.require(16 <= len(key) <= 256 and key.isascii() and not any(c.isspace() for c in key),
                  "Invalid signing secret format.")
    path = STATE / "config/binding.json"
    slots.require(not path.exists(), "Fixture is already bound.")
    cfg.update(destination=dest, secret=key)
    fd, temporary = tempfile.mkstemp(prefix=".binding-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            os.fchown(out.fileno(), 0, UID)
            os.fchmod(out.fileno(), 0o640)
            json.dump(cfg, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
        try:
            code = (
                "import json, os, pathlib; "
                "assert os.getuid() == 24081; "
                "d=json.loads(pathlib.Path('/fixture/config/binding.json').read_text()); "
                f"assert d['run'] == {cfg['run']!r} and d['destination'] == {dest!r} "
                "and bool(d['secret'])"
            )
            slots.docker("exec", FIXTURE, "python", "-c", code, timeout=5)
        except (Exception, KeyboardInterrupt):
            path.unlink()
            raise
    finally:
        Path(temporary).unlink(missing_ok=True)
    print("Fixture bound. The receiver can read the binding without logging it.")


def remove(tls):
    cfg = meta()
    current = public.read_route(ROUTE)
    slots.require(current in (None, route_config(cfg["run"], tls)), "Fixture route differs; stop.")
    names = slots.docker("ps", "-a", "--filter", f"name=^{FIXTURE}$", "-q").strip()
    if names:
        owned_container(cfg["run"])
    if current is not None:
        public.write_route(ROUTE, None)
    if names:
        slots.docker("rm", "-f", FIXTURE)
    shutil.rmtree(STATE)
    print("Fixture removed. Existing staging and production routes are unchanged.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("setup", "bind", "receipts", "remove"))
    parser.add_argument("--deployments-fenced", action="store_true")
    parser.add_argument("--retry-incomplete", action="store_true")
    args = parser.parse_args()
    if args.retry_incomplete and args.action != "setup":
        parser.error("--retry-incomplete is only valid with setup")
    try:
        slots.require(os.geteuid() == 0 and args.deployments_fenced,
                      "Use a private root session and keep ordinary staging deployments paused.")
        os.umask(0o077)
        root_private(slots.STATE)
        with (slots.STATE / "release.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.action == "bind":
                bind()
            elif args.action == "receipts":
                meta()
                path = STATE / "journal/receipts.jsonl"
                if path.exists():
                    print(path.read_text(), end="")
            else:
                tls = public.topology()
                if args.action == "setup":
                    setup(tls, retry_incomplete=args.retry_incomplete)
                else:
                    remove(tls)
    except slots.ReleaseError as exc:
        parser.exit(1, str(exc) + "\n")
    except subprocess.TimeoutExpired:
        parser.exit(1, "Docker did not respond in time. Inspect staging fixture state privately.\n")
    except (Exception, KeyboardInterrupt):
        parser.exit(1, "Fixture action stopped. Inspect staging fixture state privately.\n")


if __name__ == "__main__":
    main()
