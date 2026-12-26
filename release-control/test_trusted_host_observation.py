"""Synthetic read-only inputs, no host, R2, registry, or GitHub access."""

import json
import sys
from types import SimpleNamespace

import pytest
import trusted_host_observation as h


def fixture_config():
    return {key: f"synthetic-{i}" for i, key in enumerate(sorted(h.REQUIRED))}


def raw_config(values):
    return ("\n".join(f'{k}="{v}"' for k, v in values.items()) + "\n").encode()


def test_only_allowlisted_read_values():
    values = fixture_config()
    raw = raw_config(values) + b'UNRELATED_PRIVATE_SECRET="do-not-load"\n'
    assert h.parse_read_config(raw) == values


@pytest.mark.parametrize(
    "change", ["missing", "duplicate", "newline", "quote", "backslash", "oversize"]
)
def test_invalid_config_refused(change):
    values = fixture_config()
    field = "HOOKSTRIDE_GITHUB_READ_TOKEN"
    if change == "missing":
        del values[field]
    if change == "newline":
        values[field] = "bad\nvalue"
    if change == "quote":
        values[field] = 'bad"value'
    if change == "backslash":
        values[field] = "bad\\value"
    raw = raw_config(values)
    if change == "duplicate":
        raw += f'{field}="second"\n'.encode()
    if change == "oversize":
        raw += b"#" * (128 * 1024)
    with pytest.raises(ValueError):
        h.parse_read_config(raw)


def test_layer_order_required(monkeypatch):
    layers = ["sha256:" + x * 64 for x in "1234567"]
    monkeypatch.setattr(
        h, "DIFF_IDS", h.sha((json.dumps(layers, separators=(",", ":")) + "\n").encode())
    )
    h.verify_layers(layers)
    with pytest.raises(ValueError):
        h.verify_layers(layers[::-1])
    with pytest.raises(ValueError):
        h.verify_layers(layers[:-1])


@pytest.mark.parametrize("drift", ["none", "source", "serving", "history", "source-after"])
def test_review_only_historical_binding(monkeypatch, drift):
    source = "1" * 40
    calls = {"ref": 0, "serving": 0}

    class FakeGitHub:
        def __init__(self, token):
            assert token.startswith("synthetic-")

        def metadata(self, path):
            assert path == "/git/ref/heads/main"
            calls["ref"] += 1
            current = (
                "2" * 40
                if drift == "source" or (drift == "source-after" and calls["ref"] > 1)
                else source
            )
            return {"ref": "refs/heads/main", "object": {"sha": current}}

    class FakeBucket:
        def __init__(self, _endpoint, _bucket, _key, _secret, role):
            assert role == "READ"

    def audit(_gh, _bucket):
        return {"revision": h.LEGACY, "image": "incorrect" if drift == "history" else h.IMAGE}

    def serving():
        calls["serving"] += 1
        return {
            "serving_manifest": "wrong"
            if drift == "serving" and calls["serving"] > 1
            else h.MANIFEST
        }

    monkeypatch.setitem(
        sys.modules, "verify_production_candidate", SimpleNamespace(GitHub=FakeGitHub)
    )
    monkeypatch.setitem(
        sys.modules, "production_receipt_r2", SimpleNamespace(ReleaseBucket=FakeBucket)
    )
    monkeypatch.setitem(
        sys.modules, "production_legacy_receipt_audit", SimpleNamespace(audit=audit)
    )
    monkeypatch.setattr(h, "serving_observation", serving)
    if drift != "none":
        with pytest.raises(ValueError):
            h.observe(source, fixture_config())
    else:
        result = h.observe(source, fixture_config())
        assert result["evidence"]["deployment_authorized"] is False
        assert result["evidence"]["historical"]["image"] == h.IMAGE
        assert "synthetic-" not in json.dumps(result)


@pytest.mark.parametrize("drift", ["none", "route", "container", "driver", "health", "image"])
def test_serving_snapshot_only_reads(monkeypatch, tmp_path, drift):
    slot = "hookstride-prod-private-api-" + h.LEGACY[:7]
    calls = {"route": 0, "container": 0}

    def route(_path):
        calls["route"] += 1
        return (b"changed" if drift == "route" and calls["route"] > 1 else b"route", None)

    def docker_field(_slot, template):
        assert _slot == slot
        if template == "{{json .Id}}":
            calls["container"] += 1
            return "2" * 64 if drift == "container" and calls["container"] > 1 else "1" * 64
        assert template == "{{json .Image}}"
        return "bad" if drift == "image" else h.MANIFEST

    layers = ["sha256:" + x * 64 for x in "1234567"]
    monkeypatch.setattr(
        h, "DIFF_IDS", h.sha((json.dumps(layers, separators=(",", ":")) + "\n").encode())
    )

    def run(args):
        assert args[:3] == ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]
        if args[3] == "info":
            return json.dumps(
                [["driver-type", "wrong" if drift == "driver" else "io.containerd.snapshotter.v1"]]
            ).encode()
        assert args[3:6] == ["image", "inspect", "--format"]
        assert args[-1] == h.MANIFEST
        return json.dumps(
            {
                "{{json .Id}}": h.MANIFEST,
                "{{json .RepoDigests}}": [h.IMAGE],
                '{{json (index .Config.Labels "org.opencontainers.image.revision")}}': h.LEGACY,
                "{{json .RootFS.Layers}}": layers,
            }[args[-2]]
        ).encode()

    monkeypatch.setitem(
        sys.modules,
        "production_route_transaction",
        SimpleNamespace(
            PRODUCTION_ROUTE=tmp_path / "route",
            _read_route=route,
            identify=lambda _: slot,
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "production_deploy_shadow",
        SimpleNamespace(
            HOST_HOME=tmp_path,
            ShadowHost=lambda: SimpleNamespace(public_healthy=lambda _: drift != "health"),
            _active_revision=lambda _: h.LEGACY,
            _check_layout=lambda _: None,
            _docker_field=docker_field,
            _run=run,
        ),
    )
    monkeypatch.setattr(h, "Path", lambda _: SimpleNamespace(read_bytes=lambda: b"a" * 32))
    if drift != "none":
        with pytest.raises(ValueError):
            h.serving_observation()
    else:
        evidence = h.serving_observation()
        assert evidence["serving_manifest"] == h.MANIFEST
        assert evidence["origin_and_public_health"] is True
        assert evidence["host_pin_sha256"] != "a" * 32
