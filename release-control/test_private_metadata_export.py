"""Offline synthetic raw metadata only; no Docker command or real private data."""

import io
import json
import tarfile

import export_private_base_metadata as exporter
import production_legacy_bridge_roundtrip as original
import pytest


def fixture(monkeypatch):
    def raw(obj):
        return json.dumps(obj, separators=(",", ":")).encode()

    layers = ["sha256:" + f"{i:064x}" for i in range(7)]
    cfg = raw(
        {
            "os": "linux",
            "architecture": "amd64",
            "config": {},
            "rootfs": {"type": "layers", "diff_ids": layers},
        }
    )
    manifest = raw(
        {
            "schemaVersion": 2,
            "mediaType": original.MANIFEST_TYPE,
            "config": {
                "mediaType": original.CONFIG_TYPE,
                "digest": original.digest(cfg),
                "size": len(cfg),
            },
            "layers": [{"mediaType": original.LAYER_TYPE, "digest": v, "size": 1} for v in layers],
        }
    )
    monkeypatch.setattr(exporter, "BASE", "fixture@" + original.digest(manifest))
    monkeypatch.setattr(exporter, "BASE_CONFIG", original.digest(cfg))
    monkeypatch.setattr(
        exporter, "BASE_DIFF_IDS", original.digest(raw(layers) + b"\n").split(":")[1]
    )
    return manifest, cfg


def test_exact_metadata_export_no_overwrite(tmp_path, monkeypatch):
    manifest, cfg = fixture(monkeypatch)
    directory = tmp_path / "private-metadata"
    directory.mkdir(mode=0o700)
    tmp_path.chmod(0o700)
    monkeypatch.setattr(exporter, "verify_retained_lock", lambda: None)
    monkeypatch.setattr(exporter, "check_daemon", lambda: None)
    monkeypatch.setattr(exporter, "raw_manifest", lambda *a: manifest)

    def fake_save(args, timeout):
        assert args[:4] == ["docker", "image", "save", "-o"] and args[-1] == exporter.BASE
        with tarfile.open(args[4], "w") as tar:
            for key, data in (
                (
                    "manifest.json",
                    b'[{"Config":"config.json","Layers":["1","2","3","4","5","6","7"]}]',
                ),
                ("config.json", cfg),
            ):
                info = tarfile.TarInfo(key)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return b""

    monkeypatch.setattr(exporter, "run", fake_save)
    doc = exporter.export(directory)
    assert doc["publication_authorized"] is False and doc["secret_upload"] is False
    assert (directory / "base.manifest").read_bytes() == manifest
    assert (directory / "base.config").read_bytes() == cfg
    assert (directory / "base.config").stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError):
        exporter.export(directory)
    assert (directory / "base.config").read_bytes() == cfg


@pytest.mark.parametrize("changed", ["manifest", "config", "order"])
def test_private_metadata_export_rejects_changed_bytes(changed, monkeypatch):
    manifest, cfg = fixture(monkeypatch)
    if changed == "manifest":
        manifest += b" "
    elif changed == "config":
        cfg += b" "
    else:
        monkeypatch.setattr(exporter, "BASE_DIFF_IDS", "0" * 64)
    with pytest.raises(ValueError):
        exporter.validate_metadata(manifest, cfg)
