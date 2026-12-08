"""Build isolated Hookstride SDK source archives; never publishes or rewrites paths."""

import argparse
import gzip
import hashlib
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
LANGUAGES = {"cpp", "go", "java", "node", "php", "python", "ruby", "rust"}
REQUIRED = {"LICENSE", "README.md"}
SAFE_PATH = re.compile(r"[A-Za-z0-9_./-]+")


def git(*args):
    return subprocess.check_output(("git", "-C", str(ROOT), *args))


def safe_path(path):
    return (
        isinstance(path, str)
        and SAFE_PATH.fullmatch(path)
        and all(part not in {"", ".", ".."} for part in path.split("/"))
        and not PurePosixPath(path).is_absolute()
    )


def archive(commit, language, files):
    prefix = f"sdk/{language}/"
    rows = git("ls-tree", "-rz", commit, "--", prefix).split(b"\0")
    members = {}
    for row in rows:
        if not row:
            continue
        fields, path = row.decode("ascii").split("\t")
        mode, kind, blob = fields.split()
        name = path.removeprefix(prefix)
        if path == "sdk/python/RELEASE.md":
            continue  # Release-operator runbook stays in the private repository.
        if not path.startswith(prefix) or not safe_path(name):
            raise ValueError(f"Unexpected Git tree entry in {language}")
        if mode not in {"100644", "100755"} or kind != "blob":
            raise ValueError(f"Non-file entry in {language}: {name}")
        members[name] = (mode, blob)
    if set(members) != set(files):
        raise ValueError(f"Unexpected or missing source files in {language}")
    target = io.BytesIO()
    with gzip.GzipFile(fileobj=target, mode="wb", filename="", mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for name, (mode, blob) in sorted(members.items()):
                data = git("cat-file", "blob", blob)
                info = tarfile.TarInfo(f"hookstride-{language}/{name}")
                info.mode = int(mode[-3:], 8)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return target.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True, help="Exact commit currently checked out")
    parser.add_argument("--out", type=Path, required=True, help="A new output directory")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}", args.commit):
        parser.error("Expected an exact commit SHA")
    if args.commit != git("rev-parse", "HEAD").decode().strip():
        parser.error("The selected commit must be checked out")
    raw = git("show", f"{args.commit}:sdk/release/source-files.json")
    allowed = json.loads(raw)
    if not isinstance(allowed, dict) or set(allowed) != LANGUAGES:
        parser.error("Invalid SDK allowlist")
    for lang, files in allowed.items():
        if (
            not isinstance(files, list)
            or not all(safe_path(f) for f in files)
            or len(files) != len(set(files))
            or not REQUIRED.issubset(files)
        ):
            parser.error(f"Invalid allowlist for {lang}")
    # Do not create any output if any SDK fails its allowlist.
    blobs = {lang: archive(args.commit, lang, files) for lang, files in allowed.items()}
    args.out.mkdir(parents=True, exist_ok=False)
    checksums = []
    for lang, data in sorted(blobs.items()):
        name = f"hookstride-{lang}-source.tar.gz"
        (args.out / name).write_bytes(data)
        checksums.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
    (args.out / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
