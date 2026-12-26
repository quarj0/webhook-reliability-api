"""Hermetic recovery control-flow tests; no registry or Docker daemon."""
# ruff: noqa: E501 -- fixture shell/Python command strings

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
SOURCE = "78ba77c7623fb81450b712bd817474b2a7e7926b"
CONTROL = "65710642f8e2821c20c8d7652a41df6fb892ccb9"
OLD = "sha256:80a9c2aa41d1f4b8e3731fe5dcc3352b3e1d9338eeb8786247cf236474888af8"
NEW = "sha256:" + "1" * 64


@pytest.mark.parametrize(
    ("case", "ok", "pushed"),
    [
        ("success", True, True),
        ("old-gh-multipage", True, True),
        ("invalid-page", False, False),
        ("empty-pages", False, False),
        ("pagination-failed", False, False),
        ("wrong-link", False, False),
        ("public", False, False),
        ("unexpected-prior-tag", False, False),
        ("extra-prior-version", False, False),
        ("race-before", False, False),
        ("race-after", False, True),
        ("wrong-index", False, True),
        ("anonymous-readable", False, True),
        ("anonymous-inconclusive", False, True),
        ("push-denied", False, True),
    ],
)
def test_exact_partial_recovery(tmp_path, case, ok, pushed):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "case").write_text(case)
    gh = bindir / "gh"
    gh.write_text(
        "#!/usr/bin/env python3\n"
        + f"""import json, os, sys
from pathlib import Path
home = Path(os.environ["HOME"])
case = (home / "case").read_text()
args = sys.argv[1:]
if args == ["auth", "token"]:
    print("synthetic-fixture-token")
elif args == ["api", "user", "--jq", ".login"]:
    print("quarj0")
elif "git/ref/heads/main" in args[1]:
    print("{CONTROL}" if "private-release-control" in args[1] else "{SOURCE}")
elif args[1].startswith("repos/"):
    private = "private-release-control" in args[1]
    print(json.dumps(dict(full_name=args[1][6:], private=private, visibility="private" if private else "public", fork=False)))
elif "versions?" in args[-1]:
    old = dict(id=1847611225, name="{OLD}", metadata=dict(container=dict(tags=["bad"] if case=="unexpected-prior-tag" else [])))
    records = [old]
    if case=="extra-prior-version" or (case=="race-before" and (home/"built").exists()):
        records.append(dict(id=55,name="{NEW}",metadata=dict(container=dict(tags=["alien"]))))
    if (home/"pushed").exists():
        records.append(dict(id=77,name="{NEW}",metadata=dict(container=dict(tags=[(home/"tag").read_text()]))))
        if case=="race-after":
            old["metadata"]["container"]["tags"]=["unexpected"]
    assert "--paginate" in args and "--slurp" not in args
    if case=="empty-pages": sys.exit(0)
    if case=="old-gh-multipage":
        print(json.dumps(records[:1]))
        print(json.dumps(records[1:]))
    else:
        print(json.dumps(records))
    if case=="invalid-page": print(json.dumps(dict(error="unexpected second page")))
    if case=="pagination-failed": sys.exit(1)
else:
    print(json.dumps(dict(name="hookstride-production-django-legacy-bridge", visibility="public" if case=="public" else "private", repository=None if case=="wrong-link" else dict(full_name="quarj0/hookstride-private-release-control",private=True), version_count=2 if (home/"pushed").exists() else 1)))
"""
    )
    docker = bindir / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        + f"""import json, os, sys
from pathlib import Path
home = Path(os.environ["HOME"])
case = (home / "case").read_text()
a = sys.argv[1:]
if a == ["context", "show"]:
    print("default")
elif a[0] == "build":
    assert "--provenance=false" in a and "--sbom=false" in a
    assert "--platform" in a and a[a.index("--platform")+1]=="linux/amd64"
    (home/"built").touch()
elif a[0] == "login":
    assert sys.stdin.read().strip()=="synthetic-fixture-token"
elif a[0] == "push":
    (home/"pushed").touch()
    (home/"tag").write_text(a[1].split(":")[-1])
    if case=="push-denied": sys.exit(1)
    print("marker: digest: {NEW} size: 123")
elif a[:2] == ["buildx","imagetools"]:
    if "--raw" in a:
        print(json.dumps(dict(config=dict(digest="{NEW}"),layers=[{{"digest":"{NEW}"}}])))
    else:
        print(json.dumps(dict(digest="{NEW}",mediaType="application/vnd.oci.image.index.v1+json" if case=="wrong-index" else "application/vnd.oci.image.manifest.v1+json")))
elif a[0] != "logout":
    sys.exit(1)
"""
    )
    curl = bindir / "curl"
    curl.write_text(
        """#!/usr/bin/env python3
import os, sys
from pathlib import Path
assert sys.argv[1] == "-q"
case = (Path(os.environ["HOME"]) / "case").read_text()
print("200" if case=="anonymous-readable" else "404" if case=="anonymous-inconclusive" else "401", end="")
if case=="anonymous-readable":
    Path(sys.argv[sys.argv.index("--output")+1]).write_text('{"token":"synthetic-anonymous"}')
"""
    )
    for f in (gh, docker, curl):
        f.chmod(0o755)
    env = {"PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(tmp_path)}
    result = subprocess.run(
        [
            "bash",
            str(ROOT / "recover_partial_marker.sh"),
            "recover-exact-partial-scratch-marker-only",
            "owner-reviewed-private-granular-access",
            SOURCE,
            CONTROL,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is ok, result.stderr
    assert ("PASS: exact prior untagged version preserved" in result.stdout) is ok
    assert (tmp_path / "pushed").exists() is pushed
    assert "synthetic-fixture-token" not in result.stdout + result.stderr
