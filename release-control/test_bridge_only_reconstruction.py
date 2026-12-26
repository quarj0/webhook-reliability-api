"""Synthetic archive safety/identity tests, no registry or Docker."""

import gzip
import hashlib
import io
import json
import tarfile
from copy import deepcopy

import bridge_only_reconstruction as reconstruction
import production_legacy_bridge_roundtrip as verifier
import pytest


def raw(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def layer(index):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        data = f"layer-{index}".encode()
        info = tarfile.TarInfo(f"fixture/file-{index}")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def descriptor(kind, data):
    return {"mediaType": kind, "size": len(data), "digest": verifier.digest(data)}


def fixture(tmp_path, monkeypatch, mode):
    layers = [layer(i) for i in range(9)]
    compressed = [gzip.compress(x, mtime=0) for x in layers]
    diff_ids = [verifier.digest(x) for x in layers]
    old = {
        "os": "linux",
        "architecture": "amd64",
        "rootfs": {"type": "layers", "diff_ids": diff_ids[:7]},
        "config": {
            "User": "10001",
            "Labels": {"org.opencontainers.image.revision": verifier.REVISION},
        },
    }
    new = deepcopy(old)
    new["rootfs"]["diff_ids"] = diff_ids
    new["config"]["Labels"].update(
        {
            "org.opencontainers.image.revision": verifier.RECIPE_REVISION,
            "io.hookstride.legacy.bridge.recipe.sha256": verifier.RECIPE_SHA256,
            "io.hookstride.legacy.bridge.base.revision": verifier.REVISION,
        }
    )
    descriptors = [descriptor(verifier.LAYER_TYPE, x) for x in compressed]

    def manifest(config, n):
        return raw(
            {
                "schemaVersion": 2,
                "mediaType": verifier.MANIFEST_TYPE,
                "config": descriptor(verifier.CONFIG_TYPE, raw(config)),
                "layers": descriptors[:n],
            }
        )

    old_manifest = manifest(old, 7)
    new_manifest = manifest(new, 9)
    monkeypatch.setattr(verifier, "IMAGE", "test@" + verifier.digest(old_manifest))
    monkeypatch.setattr(verifier, "BASE_CONFIG", verifier.digest(raw(old)))
    monkeypatch.setattr(
        verifier, "BASE_DIFF_IDS", hashlib.sha256(raw(diff_ids[:7]) + b"\n").hexdigest()
    )
    monkeypatch.setattr(reconstruction, "CONFIG", verifier.digest(raw(new)))
    archive = tmp_path / "bridge.tar"
    paths = [f"blobs/layer{i}" for i in range(9)]
    with tarfile.open(archive, "w") as tar:

        def add(name, data):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

        listing = [{"Config": "config.json", "RepoTags": [], "Layers": paths}]
        if mode == "duplicate-layer":
            listing[0]["Layers"][-1] = paths[0]
        add("manifest.json", raw(listing))
        add("config.json", raw(new))
        for i, path in enumerate(paths):
            data = compressed[i] if i % 2 else layers[i]
            if mode == "bad-layer" and i == 0:
                data = layer(100)
            if mode == "bad-gzip" and i == 1:
                data = data[:-4]
            add(path, data)
        if mode == "traversal":
            add("../escape", b"bad")
        if mode == "duplicate-member":
            add(paths[0], layers[0])
        if mode == "symlink":
            info = tarfile.TarInfo("bad-link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
    if mode == "truncated":
        archive.write_bytes(archive.read_bytes()[:-100])
    if mode == "cap":
        monkeypatch.setattr(reconstruction, "MAX_TOTAL", 100)
    args = dict(
        base_manifest=old_manifest,
        base_config=raw(old),
        bridge_manifest=new_manifest,
        bridge_digest=verifier.digest(new_manifest),
        bridge_archive=archive,
        output=tmp_path / "base.tar",
        local_tag="hookstride-local-base-proof:" + "a" * 24,
    )
    if mode == "wrong-old-config":
        args["base_config"] += b" "
    if mode == "wrong-old-manifest":
        args["base_manifest"] += b" "
    return args, layers, raw(old)


@pytest.mark.parametrize(
    "mode",
    [
        "ok",
        "duplicate-layer",
        "bad-layer",
        "bad-gzip",
        "traversal",
        "duplicate-member",
        "symlink",
        "truncated",
        "cap",
        "wrong-old-config",
        "wrong-old-manifest",
    ],
)
def test_reconstruct_exact_layers(tmp_path, monkeypatch, mode):
    args, layers, config = fixture(tmp_path, monkeypatch, mode)
    if mode != "ok":
        with pytest.raises((ValueError, EOFError, OSError, tarfile.TarError)):
            reconstruction.reconstruct(**args)
        assert not args["output"].exists()
        return
    receipt = reconstruction.reconstruct(**args)
    assert receipt["deployment_authorized"] is False
    with tarfile.open(args["output"], "r:") as tar:
        listing = json.load(tar.extractfile("manifest.json"))[0]
        assert tar.extractfile(listing["Config"]).read() == config
        assert len(listing["Layers"]) == 7
        assert [tar.extractfile(path).read() for path in listing["Layers"]] == layers[:7]


@pytest.mark.parametrize("mode", [0o444, 0o644])
def test_overlay_exact_file_metadata(tmp_path, mode):
    path = tmp_path / "overlay.tar"
    data = b"postimage"
    with tarfile.open(path, "w") as archive:
        entry = tarfile.TarInfo("app/fixture/value")
        entry.uid = 10001
        entry.gid = 10001
        entry.mode = mode
        entry.size = len(data)
        archive.addfile(entry, io.BytesIO(data))
    expected = {"app/fixture/value": hashlib.sha256(data).hexdigest()}
    if mode == 0o444:
        seen = set()
        reconstruction.verify_overlay_tar(path, expected, seen)
        assert seen == set(expected)
    else:
        with pytest.raises(ValueError):
            reconstruction.verify_overlay_tar(path, expected, set())
