"""Review-only launcher generator for the separately approved retained writer."""

# ruff: noqa: E501 -- fixed shell command strings
import argparse
import re
import shlex
import sys
from pathlib import Path

from prepare_owner_local_build import require
from prepare_retained_bridge_check import generate_check, generate_launcher


def writer_check(workflow, source, runtime, plan_directory, archive, python):
    require(
        re.fullmatch(
            r"/home/quarjo/\.config/hookstride-release/[A-Za-z0-9_-]{8,64}", plan_directory
        )
    )
    require(re.fullmatch(r"/tmp/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)?", archive))
    require(re.fullmatch(r"/home/quarjo/[A-Za-z0-9/._-]+/python(?:3(?:\.[0-9]+)?)?", python))
    out = generate_check(workflow, source, runtime)
    marker = 'RECIPE_HELPER="$RECIPE_HELPER" DOCKER_HOST="$DOCKER_HOST"'
    require(out.count(marker) == 1)
    out = out.replace(
        marker,
        f"PUBLICATION_DIR={shlex.quote(plan_directory)} PUBLICATION_ROOT={shlex.quote(archive)} PUBLICATION_PYTHON={shlex.quote(python)} "
        + marker,
    )
    require(out.count("\nLOCAL\nsource_ref=") == 1)
    out = out.replace(
        "\nLOCAL\nsource_ref=",
        '\n"$PUBLICATION_PYTHON" -B -E -s "$PUBLICATION_ROOT/release-control/owner_publication_writer.py" '
        f'--reviewed-source-revision {shlex.quote(source)} --plan-directory "$PUBLICATION_DIR" '
        "--confirm owner-reviewed-exclusive-registry-publication-only\nLOCAL\nsource_ref=",
    )
    out = out.replace("verify-retained-bridge-only", "publish-retained-bridge-only")
    require("docker push" not in out and "owner_publication_writer.py" in out)
    return out


def metadata_check(workflow, source, runtime, directory, archive, python):
    # Shared retained proof, but no publication writer or push invocation.
    require(
        re.fullmatch(r"/home/quarjo/\.config/hookstride-release/[A-Za-z0-9_-]{8,64}", directory)
    )
    require(re.fullmatch(r"/tmp/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)?", archive))
    require(re.fullmatch(r"/home/quarjo/[A-Za-z0-9/._-]+/python(?:3(?:\.[0-9]+)?)?", python))
    out = generate_check(workflow, source, runtime)
    marker = 'RECIPE_HELPER="$RECIPE_HELPER" DOCKER_HOST="$DOCKER_HOST"'
    require(out.count(marker) == 1 and out.count("\nLOCAL\nsource_ref=") == 1)
    out = out.replace(
        marker,
        f"EXPORT_DIR={shlex.quote(directory)} EXPORT_ROOT={shlex.quote(archive)} EXPORT_PYTHON={shlex.quote(python)} "
        + marker,
    )
    out = out.replace(
        "\nLOCAL\nsource_ref=",
        '\n"$EXPORT_PYTHON" -B -E -s "$EXPORT_ROOT/release-control/export_private_base_metadata.py" --directory "$EXPORT_DIR" --confirm owner-approved-private-metadata-export-only\nLOCAL\nsource_ref=',
    )
    require("docker push" not in out and "owner_publication_writer.py" not in out)
    return out


def writer_launcher(raw):
    text = generate_launcher(raw)
    text = text.replace(
        'test "$mode" = verify-exclusive-retained-bridge-only',
        'test "$mode" = publish-exclusive-retained-bridge-only',
    )
    text = text.replace(
        'test "$3" = owner-confirmed-isolated-store-exclusive',
        'test "$3" = owner-confirmed-isolated-store-exclusive\n'
        'test "$5" = owner-reviewed-exclusive-registry-publication-only',
    )
    text = text.replace(
        'echo "Exclusive retained store reopened; no new build authorized."',
        'echo "Exclusive retained store reopened; no new build authorized. Registry write requires separately signed plan and typed confirmation."',
    )
    text = text.replace(
        'test -f "$here/prepare_retained_bridge_check.py"',
        'test -f "$here/prepare_retained_publication_launcher.py"',
    )
    text = text.replace(
        'uv run --no-sync --frozen python -B -E -s "$here/prepare_retained_bridge_check.py" "$workflow" \\\n  --reviewed-source-revision "$source_revision" --isolated-root "$runtime"',
        "python=$(uv run --no-sync --frozen python -B -E -s -c 'import sys; print(sys.executable)')\n"
        'archive=$(cd -- "$here/.." && pwd -P)\n'
        'uv run --no-sync --frozen python -B -E -s "$here/prepare_retained_publication_launcher.py" "$workflow" \\\n'
        '  --reviewed-source-revision "$source_revision" --isolated-root "$runtime" '
        '--plan-directory "$4" --archive "$archive" --python "$python"',
    )
    text = text.replace(
        'bash "$runtime/build.sh" verify-retained-bridge-only historical-audit-remains-separate',
        'bash "$runtime/build.sh" publish-retained-bridge-only historical-audit-remains-separate',
    )
    text = text.replace(
        "Retained exact bridge verification completed; no new build or publication.",
        "Owner-local registry write completed; independent observer and deployment approval remain separate.",
    )
    require("prepare_retained_publication_launcher.py" in text and "--plan-directory" in text)
    require("docker push" not in text)
    return text


def metadata_launcher(raw):
    text = writer_launcher(raw)
    text = text.replace(
        "publish-exclusive-retained-bridge-only", "export-exclusive-retained-base-metadata-only"
    )
    text = text.replace(
        "owner-reviewed-exclusive-registry-publication-only",
        "owner-approved-private-metadata-export-only",
    )
    text = text.replace("publish-retained-bridge-only", "verify-retained-bridge-only")
    text = text.replace('--plan-directory "$4"', '--plan-directory "$4" --metadata-export')
    text = text.replace(
        "Registry write requires separately signed plan and typed confirmation.",
        "Private metadata export only; no secret upload or registry write.",
    )
    text = text.replace(
        "Owner-local registry write completed; independent observer and deployment approval remain separate.",
        "Private metadata export completed; no secret upload or publication.",
    )
    require("--metadata-export" in text and "publish-retained" not in text)
    return text


def main():
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path)
    p.add_argument("--launcher", action="store_true")
    p.add_argument("--metadata-export", action="store_true")
    p.add_argument("--reviewed-source-revision")
    p.add_argument("--isolated-root")
    p.add_argument("--plan-directory")
    p.add_argument("--archive")
    p.add_argument("--python")
    a = p.parse_args()
    raw = a.input.read_bytes()
    if a.launcher:
        sys.stdout.write(metadata_launcher(raw) if a.metadata_export else writer_launcher(raw))
    else:
        require(
            all(
                (a.reviewed_source_revision, a.isolated_root, a.plan_directory, a.archive, a.python)
            )
        )
        sys.stdout.write(
            (metadata_check if a.metadata_export else writer_check)(
                raw,
                a.reviewed_source_revision,
                a.isolated_root,
                a.plan_directory,
                a.archive,
                a.python,
            )
        )


if __name__ == "__main__":
    main()
