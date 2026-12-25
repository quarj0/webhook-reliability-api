"""Build two local scratch stages on a disposable Actions Docker engine; no push."""

import io
import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

from prepare_legacy_bridge import FILES, LEGACY, digest, prepare

ROOT = Path.cwd()


def docker(*args):
    return subprocess.check_output(["docker", *args])


def content(image):
    cid = docker("create", image).decode().strip()
    try:
        with tarfile.open(fileobj=io.BytesIO(docker("export", cid))) as result:
            return {
                m.name.lstrip("./"): (
                    m.uid,
                    m.gid,
                    m.mode,
                    digest(result.extractfile(m).read()),
                )
                for m in result
                if m.isfile() and m.name.lstrip("./").startswith("app/")
            }
    finally:
        docker("rm", cid)


def verify_copy_layers(image, expected):
    with tarfile.open(fileobj=io.BytesIO(docker("image", "save", image))) as saved:
        manifests = json.load(saved.extractfile("manifest.json"))
        assert len(manifests) == 1
        files = set()
        for layer in manifests[0]["Layers"][-2:]:
            with tarfile.open(
                fileobj=io.BytesIO(saved.extractfile(layer).read())
            ) as archive:
                paths = set()
                for entry in archive:
                    path = entry.name.removeprefix("./").rstrip("/")
                    if entry.isdir():
                        assert not path or any(
                            x.startswith(path + "/") for x in expected
                        )
                        continue
                    assert entry.isfile() and path in expected and path not in files
                    paths.add(path)
                assert len(paths) == 1
                files.update(paths)
        assert files == expected


def inspect(image):
    return json.loads(docker("image", "inspect", image))[0]


def main():
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    run = os.environ["GITHUB_RUN_ID"]
    assert re.fullmatch(r"[0-9]+", run)
    output = Path(os.environ["RUNNER_TEMP"]) / "release2-bridge-oci"
    recipe = prepare(
        ROOT,
        Path(__file__).with_name("bridge-patches"),
        output,
        "ghcr.io/quarj0/hookstride-production-django@sha256:" + "a" * 64,
        "b" * 40,
        "linux/amd64",
    )
    # Substitute ONLY FROM for disposable fixture. The tested COPY and LABEL
    # lines are the exact emitted recipe, not a parallel implementation.
    rendered = (output / "Dockerfile").read_text().splitlines()
    assert rendered[0].endswith("a" * 64)
    old = output / "base-files"
    for name in FILES:
        dest = old / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(subprocess.check_output(["git", "show", f"{LEGACY}:{name}"]))
    (old / "sentinel").write_text("unrelated layer must remain unchanged\n")
    # Stand-in user/config: scratch is intentional. No external base pull,
    # local test supplies no runtime binary and never starts a container.
    prefix = [
        "FROM scratch AS fixture_base",
        "COPY --chown=10001:10001 base-files/ /app/",
        "USER 10001:10001",
        "WORKDIR /app",
        'ENTRYPOINT ["/app/never-run"]',
        'CMD ["fixture"]',
        "EXPOSE 8000",
        f'LABEL org.opencontainers.image.revision="{LEGACY}"',
        "FROM fixture_base AS fixture_bridge",
    ]
    (output / "Dockerfile").write_text("\n".join(prefix + rendered[1:]) + "\n")
    ignore = (output / ".dockerignore").read_text()
    (output / ".dockerignore").write_text(ignore + "!base-files/\n!base-files/**\n")
    base_image = f"r2-fixture-base:{run}"
    bridge_image = f"r2-fixture-bridge:{run}"
    try:
        for tag, stage in (
            (base_image, "fixture_base"),
            (bridge_image, "fixture_bridge"),
        ):
            subprocess.run(
                [
                    "docker",
                    "build",
                    "--network=none",
                    "--pull=false",
                    "--target",
                    stage,
                    "-t",
                    tag,
                    str(output),
                ],
                check=True,
            )
        base, bridge = inspect(base_image), inspect(bridge_image)
        baseline = base["RootFS"]["Layers"]
        assert bridge["RootFS"]["Layers"][:-2] == baseline
        for field in ("User", "WorkingDir", "Cmd", "Entrypoint", "ExposedPorts"):
            assert base["Config"][field] == bridge["Config"][field]
        labels = bridge["Config"]["Labels"]
        assert labels["io.hookstride.legacy.bridge.recipe.sha256"] == recipe
        assert labels["io.hookstride.legacy.bridge.base.revision"] == LEGACY
        assert labels["org.opencontainers.image.revision"] == "b" * 40
        before, after = content(base_image), content(bridge_image)
        expected = {"app/" + path for path in FILES}
        verify_copy_layers(bridge_image, expected)
        assert set(before) == set(after)
        assert {path for path in after if after[path] != before[path]} == expected
        for path in FILES:
            assert before["app/" + path][3] == FILES[path][2]
            assert after["app/" + path] == (10001, 10001, 0o444, FILES[path][3])
        print(
            "PASS: actual disposable OCI build; exact two overlays with base layers/config retained"
        )
    finally:
        subprocess.run(["docker", "image", "rm", bridge_image, base_image], check=False)
        shutil.rmtree(output)


if __name__ == "__main__":
    main()
