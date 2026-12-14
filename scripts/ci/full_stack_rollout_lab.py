"""Disposable real-service rehearsal for the coordinated Docker rollout.

Called only by the existing owned production-isolation laboratory. The
receipt and route are synthetic; PostgreSQL, Redis, Celery, Beat and recovery
are real. Never run against a production project or a customer database.
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops"))

from production_full_stack_docker import DockerEngine, verify_peer  # noqa: E402
from production_full_stack_transaction import Journal, apply, recover  # noqa: E402
from production_route_transaction import (  # noqa: E402
    _atomic_route,
    _read_route,
    cutover,
    encode,
    identify,
    writer_lease,
)


class Interrupted(BaseException):
    pass


def docker(*args):
    proc = subprocess.run(["docker", *args], check=True, capture_output=True,
                          text=True, timeout=75)
    return proc.stdout.strip()


def wait(check, seconds=70):
    deadline = time.monotonic() + seconds
    while True:
        try:
            if check():
                return
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("Disposable service health timed out")
        time.sleep(1)


def task_id(api):
    return docker("exec", api, "python", "manage.py", "shell", "-c",
                  "from apps.webhooks.tasks import record_worker_heartbeat; "
                  "print(record_worker_heartbeat.apply_async(ignore_result=False).id)").splitlines()[-1]


def check_task(api, identity):
    docker("exec", api, "python", "manage.py", "shell", "-c",
           "from config.celery import app; "
           f"app.AsyncResult('{identity}').get(timeout=50); "
           f"assert app.AsyncResult('{identity}').successful()")


def rehearse(project, image, folder, api, gateway, old):
    if not re.fullmatch(r"hookstride-isolation-lab-[a-f0-9]{10}", project):
        raise ValueError("Not an owned disposable project")
    socket = os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock")
    if not socket.startswith("unix:///"):
        raise ValueError("Expected a local disposable Unix engine")
    image_id = docker("image", "inspect", image, "--format", "{{.Id}}")
    old_revision = "a" * 40
    for revision, crash in (("b" * 40, True), ("c" * 40, False)):
        _rehearse_one(project, image, folder, api, gateway, old, socket, image_id,
                     old_revision, revision, crash)


def _rehearse_one(project, image, folder, api, gateway, old, socket, image_id,
                  old_revision, revision, crash):
    root = folder / ("full-stack-" + revision[:7])
    root.mkdir(mode=0o700)
    signals = root / "signals"
    signals.mkdir(mode=0o700)
    engine = DockerEngine(project, socket_path=socket[7:], signal_dir=signals)
    new = {role: engine.create_peer(role, engine.inspect(identity), image,
                                    image_id, revision)
           for role, identity in old.items()}
    plan = {
        "revision": revision, "old_revision": old_revision,
        "old_slot": "hookstride-prod-private-api-" + old_revision[:7],
        "new_slot": "hookstride-prod-private-candidate-" + revision[:7],
        "image": "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64,
        "run_id": 1, "run_attempt": 1, "old": old, "new": new, "gateway": gateway,
    }
    proxy = root / "proxy"
    proxy.mkdir(mode=0o700)
    route = proxy / "route.json"
    route.write_bytes(encode(plan["old_slot"]))
    route_journal = root / "route-journal"
    if route_journal.resolve().is_relative_to(route.parent.resolve()):
        raise RuntimeError("Disposable journal must be outside proxy configuration")
    journal = Journal(root / "transaction.json")

    class LabHost:
        lease = None
        queued = None
        interrupt_restored_worker = crash

        def lock(self):
            from contextlib import contextmanager

            @contextmanager
            def locked():
                with writer_lease(route, root / "lock") as lease:
                    self.lease = lease
                    yield lease
            return locked()

        def require_recovery_fence(self):
            return True  # test-only: no external route writer in this lab

        def validate_recovery(self, spec):
            for role in old:
                verify_peer(engine.inspect(old[role]), engine.inspect(new[role]),
                            image_id, revision)

        def validate_prepared(self, spec):
            self.validate_recovery(spec)
            wait(lambda: self.verify_restored(spec))
            return True

        def ensure_stopped(self, role, identity):
            print("Disposable drain: " + role, flush=True)
            engine.stop(role, identity)
            print("Disposable drain complete: " + role, flush=True)
            if role == "worker":
                self.queued = task_id(api)

        def healthy(self, role, identity):
            running = engine.containers(role)
            if ([obj["Id"] for obj in running] != [identity]
                    or not engine.term_ready(identity)):
                return False
            if role == "worker":
                obj = engine.inspect(identity)
                egress = obj["NetworkSettings"]["Networks"][project + "-egress"]
                assert egress["IPAddress"] == "10.240.242.2"
                docker("exec", identity, "python", "-c",
                       "from pathlib import Path; "
                       "from deploy.egress.start_worker import routed_interfaces; "
                       "assert not routed_interfaces(Path('/proc/net/route').read_text(),"
                       "Path('/proc/net/ipv6_route').read_text())")
                docker("exec", identity, "python", "manage.py", "shell", "-c",
                       "from django.db import connection; connection.ensure_connection(); "
                       "assert connection.connection.pgconn.ssl_in_use")
            return True

        def ensure_running(self, role, identity, peer):
            print("Disposable start: " + role, flush=True)
            engine.start(role, identity, peer)
            if (self.interrupt_restored_worker and role == "worker"
                    and identity == old["worker"]):
                self.interrupt_restored_worker = False
                assert engine.inspect(identity)["HostConfig"]["RestartPolicy"]["Name"] == "no"
                assert not (signals / identity).exists()
                raise Interrupted()
            wait(lambda: self.healthy(role, identity))
            if role == "worker" and self.queued:
                check_task(api, self.queued)
                self.queued = None
            engine.set_restart_policy(identity, "unless-stopped")

        def verify_new_services(self, spec):
            return all(self.healthy(role, identity) for role, identity in new.items())

        def observe(self, slot):
            return identify(route.read_bytes()) == slot

        def switch_route(self, spec):
            cutover(route, route_journal, spec["old_slot"], spec["new_slot"],
                    self.observe, lease=self.lease)
            if crash:
                raise Interrupted()

        def restore_route(self, spec):
            if route_journal.exists():
                before, _ = _read_route(route_journal / "before.json")
                after, _ = _read_route(route_journal / "candidate.json")
                current, _ = _read_route(route)
                if current == after:
                    _atomic_route(route, after, before, self.lease)
                elif current != before:
                    raise RuntimeError("Unexpected lab route")

        def verify_release(self, spec):
            return self.observe(spec["new_slot"]) and self.verify_new_services(spec)

        def verify_restored(self, spec):
            return self.observe(spec["old_slot"]) and all(
                self.healthy(role, identity) for role, identity in old.items()
            )

    host = LabHost()
    if crash:
        try:
            apply(host, journal, plan, approved_revision=revision)
        except Interrupted:
            pass
        else:
            raise AssertionError("Expected interrupted full-stack route switch")
        assert journal.read()["state"] == "pending"
        try:
            recover(host, journal)
        except Interrupted:
            pass
        else:
            raise AssertionError("Expected interruption after restored worker start")
        assert journal.read()["state"] == "pending"
        # Reconstruct the adapter, as ExecStopPost would after an interruption.
        host = LabHost()
        host.interrupt_restored_worker = False
        assert recover(host, journal) == "rolled-back"
        print("PASS: recovery resumed after restored worker start", flush=True)
        assert host.verify_restored(plan)
    else:
        assert apply(host, journal, plan, approved_revision=revision) == "committed"
        assert host.verify_release(plan)
        # Confirm a durable acknowledged receipt is finalized by the new
        # real recovery worker without an extra attempt.
        docker("exec", api, "python", "manage.py", "shell", "-c",
               "from apps.webhooks.models import Event,Endpoint,DeliveryAttempt; "
               "e=Event.objects.create(endpoint=Endpoint.objects.get(),"
               "event_type='synthetic.fullstack',payload={},status='delivering'); "
               "DeliveryAttempt.objects.create(event=e,attempt_number=1,status_code=204)")

        def repaired():
            docker("exec", api, "python", "manage.py", "shell", "-c",
                   "from apps.webhooks.models import Event; "
                   "e=Event.objects.get(event_type='synthetic.fullstack'); "
                   "assert e.status=='delivered' and e.attempts.count()==e.attempt_count==1")
            return True

        wait(repaired)
    print("PASS: disposable full-stack " + ("interrupted rollback" if crash else "commit"))
