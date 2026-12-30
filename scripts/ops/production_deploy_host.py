"""Run one verified API-only rollout on the managed production host."""

import argparse
import os
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from functools import partial

from discover_production_candidate import discover, latest_run, main_revision
from production_deploy_orchestration import run_once
from production_deploy_private import compatible, stage_private
from production_deploy_shadow import HOST_HOME, ShadowHost, _active_revision
from production_route_transaction import PRODUCTION_ROUTE, _dirsync, _read_route, cutover, identify
from production_route_transaction import reconcile as reconcile_route
from verify_production_candidate import GitHub, verified_candidate

discover_release = partial(discover, verify=partial(verified_candidate, require_r2=True))


class ProductionHost(ShadowHost):
    route = PRODUCTION_ROUTE
    journal = HOST_HOME / "pending-managed-rollout"

    def __init__(self, github=None):
        self.github = github
        self.lease = None

    @contextmanager
    def lock(self):
        with super().lock() as lease:
            self.lease = lease
            try:
                yield lease
            finally:
                self.lease = None

    def _observe(self, slot):
        """Allow Traefik reload time and require consecutive origin/edge checks."""
        deadline = time.monotonic() + 65
        consecutive = 0
        while time.monotonic() < deadline:
            try:
                observed = _active_revision(slot)
                healthy = observed[:7] == slot.rsplit("-", 1)[1] and self.public_healthy(slot)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                healthy = False
            consecutive = consecutive + 1 if healthy else 0
            if consecutive == 2:
                return True
            time.sleep(2)
        return False

    def _receipt(self, outcome, slot):
        return self.journal.with_name(f"managed-rollout-{outcome}-{slot}")

    def reconcile(self, *, apply):
        if os.path.lexists(HOST_HOME / "pending-full-stack-rollout.json"):
            raise RuntimeError("Full-stack journal requires coordinated recovery")
        if not os.path.lexists(self.journal):
            return None
        if not apply:
            raise RuntimeError("Shadow mode requires a reconciled rollout journal")
        info = self.journal.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise RuntimeError("Untrusted production rollout journal")
        proposed = identify(_read_route(self.journal / "candidate.json")[0])
        outcome = reconcile_route(self.route, self.journal, self._observe, lease=self.lease)
        receipt = self._receipt(outcome, proposed)
        if os.path.lexists(receipt):
            raise RuntimeError("An existing receipt conflicts with the pending rollout")
        os.rename(self.journal, receipt)
        _dirsync(receipt.parent)
        return outcome

    def stage_private(self, active, candidate, slot, *, before_ready=None):
        terminal = (self._receipt(result, slot) for result in ("committed", "rolled-back"))
        if any(os.path.lexists(path) for path in terminal):
            raise RuntimeError("This slot already has a terminal rollout receipt")
        if before_ready is None:
            stage_private(active, candidate, slot)
        else:
            stage_private(active, candidate, slot, before_ready=before_ready)

    def compatible(self, active, candidate, slot):
        return compatible(active, candidate, slot)

    def switch(self, active, candidate, slot):
        revision = candidate["revision"]

        def before_switch():
            # The orchestrator has already re-read and verified the R2 receipt.
            # Check the run/attempt and ref after the last wait on the old route.
            run = latest_run(self.github, revision)
            if (
                not run or run.get("id") != candidate["run_id"]
                or run.get("run_attempt") != candidate["run_attempt"]
                or run.get("status") != "completed" or run.get("conclusion") != "success"
                or _active_revision(slot) != revision
                or main_revision(self.github) != revision
            ):
                raise RuntimeError("Release identity changed at cutover")

        cutover(self.route, self.journal, active["slot"], slot, self._observe,
                lease=self.lease, before_switch=before_switch)
        self.reconcile(apply=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Permit a verified production cutover.")
    mode.add_argument("--recover", action="store_true", help="Reconcile a pending route journal.")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run the controller as root on the managed production host.")
    try:
        if args.recover:
            host = ProductionHost()
            with host.lock():
                result = host.reconcile(apply=True)
                if result is None:
                    return 0
                release = host.active()["revision"]
        else:
            github = GitHub(os.environ.get("HOOKSTRIDE_GITHUB_READ_TOKEN"))
            host = ProductionHost(github)
            # Capture the serving identity under the same lock as the action.
            result, release = run_once(host, github, discover_release, apply=args.apply)
    except (OSError, subprocess.SubprocessError, RuntimeError, TypeError, ValueError, KeyError):
        print("Managed API rollout stopped. Inspect the host journal and service status.",
              file=sys.stderr)
        return 1
    print(f"Managed API rollout result={result} served_revision={release}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
