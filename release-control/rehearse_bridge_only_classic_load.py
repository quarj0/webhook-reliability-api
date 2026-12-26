"""Actual disposable hosted classic docker load smoke; only synthetic bytes."""

import gzip
import hashlib
import json
import subprocess
import tarfile
import tempfile
from pathlib import Path
from unittest.mock import patch

import bridge_only_reconstruction as reconstruct
import production_legacy_bridge_roundtrip as verifier


def run(args):
    return subprocess.check_output(args, timeout=120, stderr=subprocess.PIPE)


def raw(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def archive_metadata(path):
    with tarfile.open(path, "r:") as tar:
        item = json.load(tar.extractfile("manifest.json"))[0]
        config = tar.extractfile(item["Config"]).read()
        layers = []
        for name in item["Layers"]:
            content = tar.extractfile(name).read()
            if content.startswith(b"\x1f\x8b"):
                content = gzip.decompress(content)
            layers.append(content)
        return config, layers


def make_manifest(config, layers):
    def desc(kind, data):
        return {"mediaType": kind, "size": len(data), "digest": verifier.digest(data)}

    return raw(
        {
            "schemaVersion": 2,
            "mediaType": verifier.MANIFEST_TYPE,
            "config": desc(verifier.CONFIG_TYPE, config),
            "layers": [
                desc(verifier.LAYER_TYPE, gzip.compress(layer, mtime=0)) for layer in layers
            ],
        }
    )


def main():
    driver = json.loads(run(["docker", "info", "--format", "{{json .DriverStatus}}"]))
    if ["driver-type", "io.containerd.snapshotter.v1"] in driver:
        raise SystemExit("Hosted runner is not classic; no equivalent Docker config-ID claim")
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        # Static synthetic binary tests actual protected UID runtime. No
        # external image pull, no prod data, only tiny scratch layers.
        code = work / "check.c"
        code.write_text("""#include <stdio.h>
#include <string.h>
#include <unistd.h>
int main(int argc,char **argv){
 char buf[64]={0}; if(getuid()!=10001||argc!=2) return 2;
 FILE *f=fopen("/fixture/value","r"); if(!f)return 3;
 if(!fgets(buf,sizeof buf,f))return 4; fclose(f);
 return strcmp(buf,argv[1])?5:0;
}""")
        run(["cc", "-static", "-O2", "-o", str(work / "check"), str(code)])
        (work / "value").write_text("before")
        for i in range(3, 8):
            (work / f"file{i}").write_text(str(i))
        base = work / "Dockerfile.base"
        base.write_text(
            "FROM scratch\nCOPY --chown=10001:10001 check /check\n"
            "COPY --chown=10001:10001 value /fixture/value\n"
            + "".join(f"COPY --chown=10001:10001 file{i} /fixture/file{i}\n" for i in range(3, 8))
            + f'LABEL org.opencontainers.image.revision="{verifier.REVISION}"\nUSER 10001:10001\n'
        )
        run(
            [
                "docker",
                "build",
                "--network=none",
                "--provenance=false",
                "--sbom=false",
                "-f",
                str(base),
                "-t",
                "fixture-base:local",
                str(work),
            ]
        )
        (work / "value").write_text("after")
        (work / "extra").write_text("extra")
        bridge = work / "Dockerfile.bridge"
        bridge.write_text(
            "FROM fixture-base:local\nCOPY --chown=10001:10001 value /fixture/value\n"
            "COPY --chown=10001:10001 extra /fixture/extra\n"
            + f'LABEL org.opencontainers.image.revision="{verifier.RECIPE_REVISION}" '
            + f'io.hookstride.legacy.bridge.recipe.sha256="{verifier.RECIPE_SHA256}" '
            + f'io.hookstride.legacy.bridge.base.revision="{verifier.REVISION}"\n'
        )
        run(
            [
                "docker",
                "build",
                "--network=none",
                "--pull=false",
                "--provenance=false",
                "--sbom=false",
                "-f",
                str(bridge),
                "-t",
                "fixture-bridge:local",
                str(work),
            ]
        )
        old_path, new_path = work / "old.tar", work / "new.tar"
        run(["docker", "image", "save", "-o", str(old_path), "fixture-base:local"])
        run(["docker", "image", "save", "-o", str(new_path), "fixture-bridge:local"])
        old_cfg, old_layers = archive_metadata(old_path)
        new_cfg, new_layers = archive_metadata(new_path)
        assert len(old_layers) == 7 and len(new_layers) == 9 and old_layers == new_layers[:7]
        base_manifest = make_manifest(old_cfg, old_layers)
        bridge_manifest = make_manifest(new_cfg, new_layers)
        base_id = verifier.digest(old_cfg)
        new_id = verifier.digest(new_cfg)
        diff_ids = json.loads(old_cfg)["rootfs"]["diff_ids"]
        tag = "hookstride-local-base-proof:" + "a" * 24
        with (
            patch.object(verifier, "IMAGE", "fixture@" + verifier.digest(base_manifest)),
            patch.object(verifier, "BASE_CONFIG", base_id),
            patch.object(
                verifier, "BASE_DIFF_IDS", hashlib.sha256(raw(diff_ids) + b"\n").hexdigest()
            ),
            patch.object(reconstruct, "CONFIG", new_id),
        ):
            proof = reconstruct.reconstruct(
                base_manifest=base_manifest,
                base_config=old_cfg,
                bridge_manifest=bridge_manifest,
                bridge_digest=verifier.digest(bridge_manifest),
                bridge_archive=new_path,
                output=work / "reconstructed.tar",
                local_tag=tag,
            )
        assert proof["deployment_authorized"] is False
        run(["docker", "image", "rm", "fixture-bridge:local", "fixture-base:local"])
        absent = subprocess.run(
            ["docker", "image", "inspect", base_id], capture_output=True, check=False
        )
        assert absent.returncode != 0
        run(["docker", "image", "load", "-i", str(work / "reconstructed.tar")])
        restored = json.loads(run(["docker", "image", "inspect", tag]))[0]
        assert restored["Id"] == base_id and restored["RootFS"]["Layers"] == diff_ids
        flags = [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user=10001:10001",
            "--entrypoint=/check",
        ]
        run(flags + [tag, "before"])
        run(["docker", "image", "load", "-i", str(new_path)])
        run(flags + ["fixture-bridge:local", "after"])
        print(
            "PASS: actual synthetic classic Docker load exact config and seven layers, "
            "protected UID pre/post runtime."
        )


if __name__ == "__main__":
    main()
