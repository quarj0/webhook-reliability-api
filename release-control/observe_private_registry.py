"""Read-only authenticated package inventory and anonymous manifest denial."""
# ruff: noqa: E501 -- fixed command and proof strings

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PACKAGE = "ghcr.io/quarj0/hookstride-production-django-legacy-bridge"
CONTROL = "quarj0/hookstride-private-release-control"
ENDPOINT = "users/quarj0/packages/container/hookstride-production-django-legacy-bridge"
MARKER = "initialize-1798282828-142006808890745652267951"
MARKER_DIGEST = "sha256:5243dac905c05c74da72a817f3f18d58a05542bbf06d5c5a569607c89b8bc8bd"
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def require(condition):
    if not condition:
        raise ValueError("Private package observation refused")


def run(args):
    return subprocess.check_output(
        args,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
        timeout=30,
    )


def unique(pairs):
    doc = {}
    for k, v in pairs:
        require(k not in doc)
        doc[k] = v
    return doc


def pages(raw):
    require(isinstance(raw, bytes) and 0 < len(raw) <= 1024 * 1024)
    decoder = json.JSONDecoder(object_pairs_hook=unique)
    remaining = raw.decode().strip()
    records = []
    while remaining:
        page, end = decoder.raw_decode(remaining)
        require(isinstance(page, list))
        records.extend(page)
        require(len(records) <= 3)
        remaining = remaining[end:].strip()
    return records


def inventory(expected_actor, *, expected_count):
    require(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", expected_actor))
    require(expected_count in (2, 3))
    actor = run(["gh", "api", "user", "--jq", ".login"]).decode().strip()
    require(actor == expected_actor)
    doc = json.loads(run(["gh", "api", ENDPOINT]), object_pairs_hook=unique)
    require(
        doc["name"] == "hookstride-production-django-legacy-bridge"
        and doc["visibility"] == "private"
        and doc["repository"]["full_name"] == CONTROL
        and doc["repository"]["private"] is True
        and doc["version_count"] == expected_count
    )
    records = pages(run(["gh", "api", "--paginate", ENDPOINT + "/versions?per_page=100"]))
    require(len(records) == expected_count)
    normalized = []
    for v in records:
        tags = v["metadata"]["container"]["tags"]
        require(type(v["id"]) is int and v["id"] > 0 and DIGEST.fullmatch(v["name"]))
        require(isinstance(tags, list) and all(isinstance(t, str) for t in tags))
        normalized.append({"id": v["id"], "name": v["name"], "tags": sorted(tags)})
    require(len({v["id"] for v in normalized}) == expected_count)
    return {
        "package": PACKAGE,
        "visibility": "private",
        "repository": CONTROL,
        "versions": sorted(normalized, key=lambda x: x["id"]),
    }


def deny_anonymous(known_ref):
    require(known_ref == MARKER or DIGEST.fullmatch(known_ref))
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        curl = [
            "curl",
            "-q",
            "--proto",
            "=https",
            "--silent",
            "--show-error",
            "--max-time",
            "20",
            "--noproxy",
            "*",
        ]
        token_status = run(
            curl
            + [
                "--output",
                str(path / "token"),
                "--write-out",
                "%{http_code}",
                "--get",
                "https://ghcr.io/token",
                "--data-urlencode",
                "service=ghcr.io",
                "--data-urlencode",
                "scope=repository:quarj0/hookstride-production-django-legacy-bridge:pull",
            ]
        ).decode()
        if token_status == "200":
            doc = json.loads((path / "token").read_text(), object_pairs_hook=unique)
            token = doc["token"]
            require(
                isinstance(token, str)
                and 0 < len(token) <= 8192
                and token.isascii()
                and not any(c.isspace() for c in token)
            )
            status = run(
                curl
                + [
                    "--output",
                    str(path / "response"),
                    "--write-out",
                    "%{http_code}",
                    "--header",
                    "Authorization: Bearer " + token,
                    "--header",
                    "Accept: application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json",
                    "https://ghcr.io/v2/quarj0/hookstride-production-django-legacy-bridge/manifests/"
                    + known_ref,
                ]
            ).decode()
            require(status in {"401", "403"})
        else:
            require(token_status in {"401", "403"})
    return True


def observe(actor, count, known_ref):
    actual = run(["gh", "api", "user", "--jq", ".login"]).decode().strip()
    require(actual == actor)
    before = inventory(actor, expected_count=count)
    require(any(v["name"] == known_ref or known_ref in v["tags"] for v in before["versions"]))
    require(deny_anonymous(known_ref))
    require(inventory(actor, expected_count=count) == before)
    return {
        "inventory": before,
        "actor": actual,
        "anonymous_denied": True,
        "acl_verified": False,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--expected-actor", required=True)
    p.add_argument("--expected-count", type=int, choices=(2, 3), required=True)
    p.add_argument("--known-ref", required=True)
    a = p.parse_args()
    try:
        print(json.dumps(observe(a.expected_actor, a.expected_count, a.known_ref), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("Private registry metadata/anonymous observation refused.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
