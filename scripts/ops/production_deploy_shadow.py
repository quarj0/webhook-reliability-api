"""Production host shadow check; never starts Docker containers or switches traffic."""
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from pathlib import Path

from discover_production_candidate import SHA, discover
from production_deploy_orchestration import run_once
from production_route_transaction import (
    PRODUCTION_LOCK,
    PRODUCTION_ROUTE,
    _read_route,
    identify,
    identify_runtime,
    runtime_hides_data_plane,
    writer_lease,
)
from verify_production_candidate import GitHub

DOMAIN = "api.hookstride.com"
NETWORKS = {"coolify", "d4nqvxmg57abggqkd2ijljnx", "d4nqvxmg57abggqkd2ijljnx_default"}
HOST_HOME = PRODUCTION_LOCK.parent


def _run(args, limit=30):
    # Do not pass control-plane tokens to child processes or include child logs
    # and arguments in user-visible errors.
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=limit, check=False, env={
                                "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                                "HOME": "/root",
                            })
    if result.returncode:
        raise RuntimeError("Host runtime inspection failed")
    return result.stdout


def _probe(origin, path, expected, expected_revision, *, data_plane=None, absent_data_plane=False):
    args = ["/usr/bin/curl", "-q", "--noproxy", "*", "--proto", "=https",
            "--silent", "--show-error", "--connect-timeout", "3", "--max-time", "8",
            "-H", "Cache-Control: no-cache", "--output", "/dev/null", "--dump-header", "-"]
    if origin:
        args += ["--resolve", f"{DOMAIN}:443:127.0.0.1"]
    args.append(f"https://{DOMAIN}{path}?hookstride_probe={secrets.token_hex(8)}")
    lines = _run(args, 10).decode("iso-8859-1").splitlines()
    pattern = re.compile(r"HTTP/[0-9.]+ (\d{3})(?: .*)?")
    codes = [match[1] for line in lines if (match := pattern.fullmatch(line))]
    headers = [line.partition(":")[2].strip() for line in lines
               if line.partition(":")[0].lower() == "x-hookstride-api-release"]
    plane_headers = [line.partition(":")[2].strip() for line in lines
                     if line.partition(":")[0].lower() == "x-hookstride-data-plane"]
    return (codes == [str(expected)] and headers == [expected_revision]
            and (not plane_headers if absent_data_plane
                 else data_plane is None or plane_headers == [data_plane]))


def _check_layout(route):
    for path in (Path("/data"), Path("/data/coolify"), route.parent.parent, route.parent):
        mode = path.lstat()
        if not stat.S_ISDIR(mode.st_mode):
            raise RuntimeError("Production route directory must not be a symlink")
        if (mode.st_uid, mode.st_gid, stat.S_IMODE(mode.st_mode)) == (9999, 0, 0o700):
            continue
        if mode.st_uid != 0 or mode.st_mode & 0o022:
            raise RuntimeError("Untrusted production route directory")
    info = HOST_HOME.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise RuntimeError("Untrusted production controller directory")


def _docker_field(slot, template):
    return json.loads(_run(["/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
                            "inspect", "--type", "container", "--format", template, slot]))


def _active_revision(slot, *, private_network=None):
    revision = _docker_field(
        slot, '{{json (index .Config.Labels "org.opencontainers.image.revision")}}',
    )
    if not isinstance(revision, str) or SHA.fullmatch(revision) is None:
        raise RuntimeError("Container does not identify an exact release")
    running = _docker_field(slot, "{{json .State.Running}}")
    restart = _docker_field(slot, "{{json .HostConfig.RestartPolicy.Name}}")
    mode = _docker_field(slot, "{{json .HostConfig.NetworkMode}}")
    ports = _docker_field(slot, "{{json .HostConfig.PortBindings}}")
    traefik = _docker_field(slot, '{{json (index .Config.Labels "traefik.enable")}}')
    networks = _docker_field(slot, "{{json .NetworkSettings.Networks}}")
    expected_networks = NETWORKS if private_network is None else NETWORKS | {private_network}
    if (running is not True or restart != "unless-stopped" or mode != "coolify"
            or ports not in ({}, None) or traefik != "false"
            or not isinstance(networks, dict) or set(networks) != expected_networks):
        raise RuntimeError("Active container does not match the private production profile")
    return revision


class ShadowHost:
    route = PRODUCTION_ROUTE

    def lock(self):
        _check_layout(PRODUCTION_ROUTE)
        return writer_lease(PRODUCTION_ROUTE, PRODUCTION_LOCK)

    def reconcile(self, *, apply):
        # Shadow mode refuses unresolved transactions rather than recovering them.
        if apply or os.path.lexists(HOST_HOME / "pending-managed-rollout"):
            raise RuntimeError("Shadow check cannot modify or recover routing")

    def active(self):
        route, _ = _read_route(self.route)
        slot = identify(route)
        return {"slot": slot, "revision": _active_revision(slot)}

    def public_healthy(self, slot):
        revision = slot.rsplit("-", 1)[1]
        return all(_probe(origin, path, status, revision)
                   for origin in (True, False)
                   for path, status in (("/ready/", 200), ("/api/v1/events/", 401)))


class RuntimeShadowHost(ShadowHost):
    """Read-only observation of a commissioned, generation-matched runtime route."""

    def active(self):
        from production_full_stack_docker import DockerEngine
        from production_full_stack_drain import GO_PROJECT
        from production_full_stack_go import ingress_profile

        route, _ = _read_route(self.route)
        slot = identify_runtime(route)
        short = slot.rsplit("-", 1)[1]
        go_slot = "hookstride-prod-managed-go-api-" + short
        engine = DockerEngine(GO_PROJECT)
        go = engine.inspect(go_slot)
        revision = go["Config"]["Labels"].get("org.opencontainers.image.revision")
        if not isinstance(revision, str) or not SHA.fullmatch(revision) or revision[:7] != short:
            raise RuntimeError("Go ingress does not identify the serving revision")
        private = ingress_profile(engine, "go-api", go, revision)
        if (private in NETWORKS or go["State"]["Running"] is not True
                or go["HostConfig"]["RestartPolicy"]["Name"] != "unless-stopped"
                or _active_revision(slot, private_network=private) != revision):
            raise RuntimeError("Serving Go and Django generations differ")
        return {"slot": slot, "revision": revision}

    def public_healthy(self, slot):
        revision = slot.rsplit("-", 1)[1]
        go_slot = "hookstride-prod-managed-go-api-" + revision
        # Public health is intentionally liveness; independently verify the
        # exact serving container's private DB readiness and isolation.
        for command in ("check-worker-network", "check-health"):
            _run(["/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
                  "exec", go_slot, "/hookstride-data-plane", command], 10)
        route, _ = _read_route(self.route)
        if identify_runtime(route) != slot:
            return False
        plane = ({"absent_data_plane": True} if runtime_hides_data_plane(route)
                 else {"data_plane": "go"})
        return all(
            _probe(origin, "/ready/", 200, revision)
            and _probe(origin, "/control/v2/me/", 401, revision)
            and _probe(origin, "/api/v2/health/", 200, revision, **plane)
            and _probe(origin, "/api/v2/events/", 401, revision, **plane)
            for origin in (True, False)
        )


def main():
    if os.geteuid() != 0 or len(sys.argv) != 1:
        print("Run the shadow check as root on production, without arguments.", file=sys.stderr)
        return 2
    try:
        result = run_once(ShadowHost(), GitHub(os.environ.get("HOOKSTRIDE_GITHUB_READ_TOKEN")),
                          discover, apply=False)
    except (OSError, subprocess.SubprocessError, RuntimeError, TypeError, ValueError, KeyError):
        print("Managed production shadow check refused; no rollout was attempted.", file=sys.stderr)
        return 1
    print(f"Managed API shadow result: {result.status} served_revision={result.served_revision}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

