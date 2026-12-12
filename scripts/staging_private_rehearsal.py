#!/usr/bin/env python3
"""Rehearse private Django blue/green without a customer account or reusable credential."""

import argparse
import fcntl
import http.client
import json
import os
import re
import secrets
import subprocess
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from scripts import staging_api_release as slots

PRODUCTION_PROJECT = "d4nqvxmg57abggqkd2ijljnx"
PUBLIC_ROUTE = Path("/data/coolify/proxy/dynamic/hookstride-staging-api-cutover.yaml")
TOKEN_ENV = "HOOKSTRIDE_PROBE_TOKEN"
TOKEN_PATTERN = re.compile(r"whrctl_[A-Za-z0-9_-]{30,256}")
RESULT = "HOOKSTRIDE_PRIVATE_PROBE="

CREATE = """
import os
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from apps.controlplane.models import AccountMembership, ControlToken

hosts = {host.strip() for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",")}
if "api-dev.hookstride.com" not in hosts or {"api.hookstride.com", "hookstride.com", "*"} & hosts:
    raise RuntimeError("Not a staging API")
with transaction.atomic():
    user = get_user_model()(username=identity, email=address, is_active=True)
    user.set_unusable_password()
    user.save(force_insert=True)
    if user.is_staff or user.is_superuser or AccountMembership.objects.filter(user=user).exists():
        raise RuntimeError("Unexpected access on a new probe identity")
    obj, token = ControlToken.issue(
        user=user, name="Private staging readiness probe",
        expires_at=timezone.now() + timedelta(minutes=10),
    )
print("HOOKSTRIDE_PRIVATE_PROBE=" + token, flush=True)
"""

CLEAN = """
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from apps.controlplane.models import AccountMembership, ControlToken

with transaction.atomic():
    user = get_user_model().objects.select_for_update().filter(
        username=identity, email=address, is_staff=False, is_superuser=False,
    ).first()
    if user is not None:
        ControlToken.objects.filter(user=user, name="Private staging readiness probe").update(
            is_active=False, revoked_at=timezone.now(),
        )
        if not AccountMembership.objects.filter(user=user).exists():
            user.delete()
"""


def safe_state():
    slots.require(os.geteuid() == 0, "Use a private root operator session.")
    slots.require(slots.STATE.is_dir() and not slots.STATE.is_symlink()
                  and slots.STATE.stat().st_uid == 0 and not slots.STATE.stat().st_mode & 0o077,
                  "Existing root-private staging rehearsal state required.")
    nginx = slots.STATE / "bin/nginx"
    slots.require(nginx.parent.is_dir() and not nginx.parent.is_symlink()
                  and nginx.parent.stat().st_uid == 0 and not nginx.parent.stat().st_mode & 0o022
                  and nginx.is_file() and not nginx.is_symlink() and nginx.stat().st_uid == 0
                  and not nginx.stat().st_mode & 0o022 and os.access(nginx, os.X_OK),
                  "The existing root-controlled rehearsal Nginx binary is required.")
    slots.require(not PUBLIC_ROUTE.exists() and not (slots.STATE / "traefik.pending.json").exists(),
                  "The public staging route must be detached before private rehearsal.")
    return nginx


def database_name(dsn):
    parsed = urlsplit(dsn)
    name = unquote(parsed.path.removeprefix("/"))
    slots.require(parsed.scheme in {"postgres", "postgresql"} and parsed.hostname and name
                  and "/" not in name, "A named PostgreSQL database is required for this check.")
    return name


def staged_source():
    source = slots.live_source()
    env = slots.environment(source["Config"]["Env"])
    hosts = {item.strip() for item in env.get("DJANGO_ALLOWED_HOSTS", "").split(",")}
    slots.require(slots.HOST in hosts and not {"api.hookstride.com", "hookstride.com", "*"} & hosts,
                  "Source is not restricted to staging.")
    database = env.get("DATABASE_URL", "")
    prod_ids = slots.docker(
        "ps", "--filter", "label=com.docker.compose.project=" + PRODUCTION_PROJECT,
        "--filter", "label=com.docker.compose.service=api", "-q",
    ).decode().split()
    slots.require(
        len(prod_ids) == 1, "Cannot confirm the existing production database is separate.",
    )
    prod = slots.inspect("container", prod_ids[0])
    prod_env = slots.environment(prod["Config"]["Env"])
    slots.require(
        database_name(database) != database_name(prod_env.get("DATABASE_URL", "")),
        "Refusing to write where staging and production share a database name.",
    )
    for color in ("blue", "green"):
        slots.check_slot(color)
        candidate = slots.inspect("container", slots.slot_name(color))
        candidate_env = slots.environment(candidate["Config"]["Env"])
        slots.require(candidate_env.get("DATABASE_URL") == database,
                      "Both staging slots must use the same staging database as the original.")
    return source["Id"]


def run_django(container, text, identity, address):
    code = f"identity = {identity!r}\naddress = {address!r}\n" + text
    return slots.docker(
        "exec", container, "python", "manage.py", "shell", "--command", code, timeout=45,
    ).decode()


@contextmanager
def private_credential(container):
    slots.require(TOKEN_ENV not in os.environ, "Unset any existing probe token before rehearsing.")
    identity = "hookstride-private-probe-" + secrets.token_hex(16)
    address = identity + "@example.invalid"
    try:
        output = run_django(container, CREATE, identity, address)
        values = [line.removeprefix(RESULT) for line in output.splitlines()
                  if line.startswith(RESULT)]
        slots.require(len(values) == 1 and TOKEN_PATTERN.fullmatch(values[0]),
                      "No private staging credential was issued.")
        os.environ[TOKEN_ENV] = values[0]
        yield address
    finally:
        os.environ.pop(TOKEN_ENV, None)
        run_django(container, CLEAN, identity, address)


def confirm_profile(port, address):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        client.request("GET", "/control/v1/me/", headers={
            "Host": slots.HOST,
            "X-Forwarded-Proto": "https",
            "Authorization": "Bearer " + os.environ[TOKEN_ENV],
            "Accept": "application/json",
        })
        response = client.getresponse()
        slots.require(response.status == 200, "Private authenticated profile was not accepted.")
        value = json.loads(response.read(65537))
        user = value.get("user") if isinstance(value, dict) else None
        slots.require(isinstance(user, dict) and user.get("email") == address
                      and value.get("memberships") == [] and value.get("support_staff") is False,
                      "Private probe did not return the isolated account.")
    finally:
        client.close()


def run(args):
    slots.require(
        args.deployments_fenced, "Confirm that both ordinary staging deploy paths are paused.",
    )
    nginx = safe_state()
    os.environ["PATH"] = f"{nginx.parent}:/usr/sbin:/usr/bin:/sbin:/bin"
    proxy_dir = slots.STATE / "proxy"
    with (slots.STATE / "release.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        slots.require(not proxy_dir.is_symlink(), "Unexpected private proxy path.")
        pending = (proxy_dir / "cutover.pending.json").exists()
        slots.require(
            not pending or args.recover, "Private recovery is required; rerun with --recover.",
        )
        source = staged_source()
        if args.preflight:
            print("Private staging slots and separate database verified. No DB or route changes.")
            return
        slots.require(bool(args.infra_checkout), "Provide the reviewed infrastructure checkout.")
        slots.command([
            "git", "-C", args.infra_checkout, "cat-file", "-e",
            f"{slots.INFRA}:deploy/api_cutover.py",
        ])
        with private_credential(source) as address:
            for color in ("blue", "green"):
                confirm_profile(slots.slot_port(color), address)
            if args.recover:
                slots.control("recover", "blue", args.infra_checkout)
                return
            initial = "switch" if (proxy_dir / "nginx.conf").is_file() else "init"
            for action, color in [(initial, "blue"), ("switch", "green"), ("switch", "blue")]:
                slots.control(action, color, args.infra_checkout)
            confirm_profile(slots.PORTS[0], address)
    print("Private authenticated blue → green → blue passed; public route was not changed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--infra-checkout")
    parser.add_argument("--deployments-fenced", action="store_true")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--preflight", action="store_true")
    actions.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    try:
        run(args)
    except (slots.ReleaseError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        msg = str(exc) if isinstance(exc, slots.ReleaseError) else "Inspect the private rehearsal."
        parser.exit(1, msg + "\n")


if __name__ == "__main__":
    main()
