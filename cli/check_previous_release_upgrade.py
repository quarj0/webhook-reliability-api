"""Verify an upgrade from the actual immutable PyPI release, never publish it."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

PREVIOUS = "1.2.0"
PREVIOUS_WHEEL = "hookstride_cli-1.2.0-py3-none-any.whl"
PREVIOUS_DIGEST = "a5befc6acfae47ef94812e50112d4ff97749ed4c2f0871836b214da764144428"
PROJECTS = {
    "production": "11111111-1111-4111-8111-111111111111",
    "dev": "22222222-2222-4222-8222-222222222222",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download_previous(destination: Path) -> None:
    opener = build_opener(NoRedirect())
    with opener.open(f"https://pypi.org/pypi/hookstride-cli/{PREVIOUS}/json", timeout=30) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise RuntimeError("PyPI metadata exceeds expected size")
    metadata = json.loads(raw)
    if metadata["info"]["name"] != "hookstride-cli" or metadata["info"]["version"] != PREVIOUS:
        raise RuntimeError("Unexpected published package metadata")
    entry = next(item for item in metadata["urls"] if item["filename"] == PREVIOUS_WHEEL)
    url = urlsplit(entry["url"])
    if (
        (url.scheme, url.hostname, url.username, url.password)
        != ("https", "files.pythonhosted.org", None, None)
        or url.port not in (None, 443) or url.query or url.fragment
        or not url.path.endswith("/" + PREVIOUS_WHEEL)
    ):
        raise RuntimeError("Unexpected published package origin")
    if entry["digests"]["sha256"] != PREVIOUS_DIGEST:
        raise RuntimeError("Published artifact metadata does not match immutable digest")
    with opener.open(entry["url"], timeout=30) as response:
        if urlsplit(response.geturl()).hostname != "files.pythonhosted.org":
            raise RuntimeError("Unexpected wheel download redirect")
        wheel = response.read(1024 * 1024 + 1)
    if len(wheel) > 1024 * 1024 or hashlib.sha256(wheel).hexdigest() != PREVIOUS_DIGEST:
        raise RuntimeError("Published wheel bytes do not match immutable digest")
    destination.write_bytes(wheel)


def command_interface(wheel: Path) -> dict[tuple[str, str], set[str]]:
    with zipfile.ZipFile(wheel) as archive:
        tree = ast.parse(archive.read("hookstride_cli/main.py"))
    commands = {}
    for item in ast.walk(tree):
        if not isinstance(item, ast.FunctionDef):
            continue
        for decorator in item.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and isinstance(decorator.func.value, ast.Name)
                and decorator.func.attr in ("command", "callback")
            ):
                if decorator.func.attr == "callback":
                    name = "root"
                elif decorator.args and isinstance(decorator.args[0], ast.Constant):
                    name = decorator.args[0].value
                else:
                    name = item.name.replace("_", "-")
                commands[(decorator.func.value.id, name)] = {arg.arg for arg in item.args.args}
    return commands


def require_compatible_interface(previous: Path, candidate: Path) -> None:
    """Every original CLI command and argument remains available after upgrade."""
    old, new = command_interface(previous), command_interface(candidate)
    if not old or any(command not in new or not args.issubset(new[command]) for command, args in old.items()):
        raise RuntimeError("Candidate removed a published command or argument")
    print(f"Verified all {len(old)} previously published commands and root options")


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    project = tomllib.loads((repo / "cli" / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    expected = project["version"]
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist").resolve()
    wheels = list(dist.glob(f"hookstride_cli-{expected}-*.whl"))
    if len(wheels) != 1:
        raise RuntimeError("Expected exactly one candidate wheel")
    wheel = wheels[0]
    env = {name: value for name, value in os.environ.items() if not name.startswith("HOOKSTRIDE_")}
    with tempfile.TemporaryDirectory(prefix="hookstride-cli-upgrade-") as directory:
        root = Path(directory)
        previous = root / PREVIOUS_WHEEL
        download_previous(previous)
        require_compatible_interface(previous, wheel)
        venv = root / "venv"
        subprocess.run(["uv", "venv", "--python", sys.executable, str(venv)], check=True, env=env)
        python = venv / "bin" / "python"
        hookstride = venv / "bin" / "hookstride"
        subprocess.run(["uv", "pip", "install", "--python", str(python), str(previous)], check=True, env=env)
        settings = root / "settings.json"
        payload = json.dumps({"projects": PROJECTS})
        settings.write_text(payload, encoding="utf-8")
        env["HOOKSTRIDE_CONFIG_FILE"] = str(settings)

        def command(*args: str) -> str:
            return subprocess.check_output([str(hookstride), *args], env=env, text=True, cwd=root)

        assert command("--version").strip() == f"hookstride {PREVIOUS}"
        before = json.loads(command("--json", "config", "show"))
        assert before["project"] == PROJECTS["production"] and before["api_version"] == "v1"
        subprocess.run([
            "uv", "pip", "install", "--python", str(python), "--reinstall-package",
            "hookstride-cli", "--no-deps", str(wheel),
        ], check=True, env=env)
        assert command("--version").strip() == f"hookstride {expected}"
        for name, version in (("production", "v2"), ("dev", "v2")):
            config = json.loads(command("--env", name, "--json", "config", "show"))
            assert config["project"] == PROJECTS[name] and config["api_version"] == version
        assert json.loads(command("--env", "production", "--api-version", "v1", "--json", "config", "show"))["api_version"] == "v1"
        assert settings.read_text(encoding="utf-8") == payload
        env["HOOKSTRIDE_TEST_CLI_EXECUTABLE"] = str(hookstride)
        subprocess.run([
            "uv", "run", "--locked", "--project", "cli", "pytest", "-c", "cli/pyproject.toml", "-q",
            "cli/tests/test_version_compatibility.py",
        ], check=True, cwd=repo, env=env)
        print(f"Verified exact PyPI {PREVIOUS} -> {expected} wheel upgrade, settings and HTTPS contracts")


if __name__ == "__main__":
    main()
