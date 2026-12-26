"""One-shot fresh launch coordination: review-only, not a production CLI.

The operator may explicitly choose to reset only reviewed Hookstride application
objects in the existing PostgreSQL database for first Release 2 launch.
This does not change ordinary controller eligibility or enable any
host operation. A separately reviewed concrete adapter must implement each
proof and the existing production route writer lock; it must not fake receipt
verification or bypass the regular controller. No credentials, connection or
Docker commands are handled here.
"""
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path
from uuid import UUID

SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
HASH = re.compile(r"[0-9a-f]{64}")
DATABASE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
SLOT = re.compile(r"hookstride-prod-private-(?:candidate|fallback|api)-([0-9a-f]{7})")
ROLES = ("django", "go", "go_egress")
FIELDS = {
    "old_revision", "old_slot", "old_config", "old_database", "old_database_oid",
    "new_database", "new_database_oid", "database_server_pin", "new_target",
    "candidate_revision", "new_slot", "run_id", "run_attempt", "images",
    "candidate_receipt_sha256", "old_backup_sha256", "restore_proof_sha256",
    "empty_schema_proof_sha256", "restricted_runtime_proof_sha256", "route_plan_sha256",
    "legacy_quiescence_proof_sha256", "same_database_reset_scope_sha256",
}
STATES = (
    "prepared", "maintenance", "old-drained", "reset-authorized", "schema-reset",
    "new-route-fenced", "committed",
    "opened", "rollback-authorized", "rolled-back",
)
MAX_BYTES = 16384


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "Duplicate journal field")
    return value


def fingerprint(plan):
    encoded = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


DEFERRED = {"new_target", "empty_schema_proof_sha256", "restricted_runtime_proof_sha256"}


def validate(plan, *, pending=False):
    require(type(plan) is dict and set(plan) == FIELDS, "Invalid fresh-cutover plan fields")
    for key in ("old_revision", "candidate_revision"):
        require(type(plan[key]) is str and SHA.fullmatch(plan[key]), "Exact release SHA required")
    require(plan["old_revision"] != plan["candidate_revision"], "Candidate equals old release")
    old = SLOT.fullmatch(plan["old_slot"]) if type(plan["old_slot"]) is str else None
    require(old is not None and old[1] == plan["old_revision"][:7], "Invalid serving slot")
    expected_slot = "hookstride-prod-private-candidate-" + plan["candidate_revision"][:7]
    require(plan["new_slot"] == expected_slot and plan["old_slot"] != plan["new_slot"],
            "Invalid fresh candidate slot")
    require(type(plan["old_config"]) is str and DIGEST.fullmatch(plan["old_config"]),
            "Exact old image config required")
    for key in ("old_database", "new_database"):
        require(type(plan[key]) is str and DATABASE.fullmatch(plan[key])
                and plan[key] != "hookstride_go_staging", "Invalid database identity")
    require(plan["old_database"] == plan["new_database"], "Reset must keep exact database name")
    for key in ("old_database_oid", "new_database_oid", "run_id", "run_attempt"):
        require(type(plan[key]) is int and plan[key] > 0, "Invalid immutable database/run identity")
    require(plan["old_database_oid"] == plan["new_database_oid"],
            "Reset must keep exact database OID")
    try:
        target = UUID(plan["new_target"]) if plan["new_target"] is not None else None
    except (TypeError, ValueError, AttributeError):
        raise ValueError("Exact new Go authority required") from None
    require((pending and target is None) or (target is not None and target.int != 0
            and str(target) == plan["new_target"]), "Invalid new authority")
    images = plan["images"]
    require(type(images) is dict and set(images) == set(ROLES), "Incomplete immutable image set")
    prefixes = {
        "django": "ghcr.io/quarj0/hookstride-production-django@",
        "go": "ghcr.io/quarj0/hookstride-production-go@",
        "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress@",
    }
    for role in ROLES:
        value = images[role]
        require(type(value) is str and value.startswith(prefixes[role])
                and DIGEST.fullmatch(value.removeprefix(prefixes[role])), "Invalid candidate image")
    for key in FIELDS:
        if key.endswith("_sha256") or key == "database_server_pin":
            if pending and key in DEFERRED and plan[key] is None:
                continue
            require(type(plan[key]) is str and HASH.fullmatch(plan[key]),
                    "Exact proof hash required")
    return plan


class Journal:
    """Separate durable journal; adapter owns ordinary route writer/recovery fence."""

    def __init__(self, path):
        self.path = Path(path)
        parent = self.path.parent
        info = parent.lstat()
        require(parent.resolve() == parent.absolute() and stat.S_ISDIR(info.st_mode)
                and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
                "Untrusted fresh launch journal directory")

    def exists(self):
        return os.path.lexists(self.path)

    def _read_record(self, stream):
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077, "Untrusted journal")
        data = stream.read(MAX_BYTES + 1)
        require(0 < len(data) <= MAX_BYTES, "Invalid journal size")
        value = json.loads(data, object_pairs_hook=unique)
        require(type(value) is dict and set(value) == {"plan", "state", "fingerprint"}
                and value["state"] in STATES, "Invalid journal state")
        validate(value["plan"], pending=value["state"] in (
            "prepared", "maintenance", "old-drained", "reset-authorized",
            "rollback-authorized", "rolled-back",
        ))
        require(value["fingerprint"] == fingerprint(value["plan"]), "Journal fingerprint mismatch")
        return value

    def read(self):
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            return self._read_record(stream)

    def _sync_parent(self):
        parent = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)

    def ensure_durable(self, plan, state):
        expected = {"plan":plan, "state":state, "fingerprint":fingerprint(plan)}
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            require(self._read_record(stream) == expected, "Journal authority changed")
            os.fsync(stream.fileno())
            self._sync_parent()
            require(os.path.samestat(os.fstat(stream.fileno()), self.path.lstat())
                    and self.read() == expected, "Journal authority changed during sync")

    def _write(self, record, *, initial):
        data = (json.dumps(record, sort_keys=True) + "\n").encode()
        require(len(data) <= MAX_BYTES, "Journal too large")
        fd, tmp = tempfile.mkstemp(prefix=".fresh-cutover-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if initial:
                os.link(tmp, self.path)  # never overwrite an existing transaction
                os.unlink(tmp)
            else:
                os.replace(tmp, self.path)
            self._sync_parent()
        finally:
            Path(tmp).unlink(missing_ok=True)

    def begin(self, plan):
        self._write({"plan":validate(plan, pending=True), "state":"prepared",
                     "fingerprint":fingerprint(plan)},
                    initial=True)

    def bind_reset_result(self, pending, completed):
        """Bind real post-reset proofs without replacing pre-reset identity."""
        validate(pending, pending=True)
        validate(completed)
        require(all(pending[key] is None for key in DEFERRED), "Expected deferred reset evidence")
        require(all(pending[key] == completed[key] for key in FIELDS - DEFERRED),
                "Pre-reset approval identity changed")
        self.ensure_durable(pending, "reset-authorized")
        self._write({"plan": completed, "state": "schema-reset",
                     "fingerprint": fingerprint(completed)},
                    initial=False)

    def advance(self, plan, before, after):
        require(before in STATES and after in STATES, "Unknown transition")
        allowed = {
            "prepared": {"maintenance", "rollback-authorized"},
            "maintenance": {"old-drained", "rollback-authorized"},
            "old-drained": {"reset-authorized", "rollback-authorized"},
            "reset-authorized": {"schema-reset", "rollback-authorized"},
            "schema-reset": {"new-route-fenced", "rollback-authorized"},
            "new-route-fenced": {"committed", "rollback-authorized"},
            "committed": {"opened"},
            "rollback-authorized": {"rolled-back"},
        }
        require(after in allowed.get(before, set()), "Invalid journal transition")
        if after in ("schema-reset", "new-route-fenced", "committed", "opened"):
            validate(plan)
        require(self.read() == {"plan":plan, "state":before, "fingerprint":fingerprint(plan)},
                "Journal changed")
        self._write({"plan":plan, "state":after, "fingerprint":fingerprint(plan)},initial=False)


def _restore_before_commit(host, journal, plan, state):
    # A new write may never be lost by restoring the old database/route. A
    # crashed adapter must prove the new write fence still covers ALL paths.
    require(host.verify_new_write_fence(plan) is True, "New writes cannot be excluded")
    require(host.fence_old_writes_for_rollback(plan) is True, "Old writes not fenced for rollback")
    # The old runtime is incompatible with the new/reset schema. Once reset
    # could have begun, restore the exact verified pre-reset backup under both
    # writer fences before even considering old route/start. A partial reset
    # or interrupted restore must never permit opening the old writer.
    if state in ("reset-authorized", "schema-reset", "new-route-fenced"):
        require(host.verify_owner_restore_authority(plan) is True,
                "Exact owner backup restoration authorization required")
        require(host.restore_old_backup_while_fenced(plan) is True, "Old backup restore refused")
    require(host.verify_old_database_unchanged(plan) is True, "Old database identity/state changed")
    require(host.restore_old_route_while_fenced(plan) is True, "Old route restore failed")
    require(host.verify_old_rollback_route(plan) is True, "Old route/DB pin mismatch")
    journal.advance(plan,state,"rollback-authorized")
    _forward_after_rollback_authority(host,journal,plan)


def _forward_after_rollback_authority(host, journal, plan):
    # Even a visible rename can be lost to power loss if the parent sync failed.
    # Never reopen the old writer until its restored authority is durable.
    journal.ensure_durable(plan,"rollback-authorized")
    require(host.verify_new_write_fence(plan) is True, "New writes cannot be excluded")
    require(host.verify_old_rollback_route(plan) is True, "Old route/DB pin mismatch")
    require(host.ensure_old_writers_only(plan) is True, "Old singleton recovery refused")
    require(host.verify_old_private_health(plan) is True, "Old release not healthy")
    require(host.open_old_route(plan) is True, "Old route remains fenced")
    require(host.verify_old_public_health(plan) is True, "Old public release not healthy")
    journal.advance(plan,"rollback-authorized","rolled-back")


def _forward_after_commit(host, journal, plan):
    # Commit is fsynced BEFORE any public new writes are possible. Even if
    # actual writes are unknown after a crash, never restore old automatically.
    journal.ensure_durable(plan,"committed")
    require(host.verify_new_route_and_database(plan) is True, "Committed fresh route drift")
    require(host.verify_old_writers_stopped(plan) is True, "Old writer may still be active")
    require(host.ensure_new_writers_only(plan) is True, "New singleton authority unavailable")
    require(host.open_new_route(plan) is True, "Committed route remains in maintenance")
    require(host.verify_new_public_health(plan) is True, "Fresh release needs forward recovery")
    journal.advance(plan,"committed","opened")


def apply(host, journal, plan, *, approved_plan_sha256):
    """Run only under the real separately reviewed host adapter.

    Its exact boolean-returning proofs must authenticate current main receipts,
    same database identity and exact app object scope, backup/restore, zero obligations,
    restrictive role/TLS/network conditions, and first dual route. In
    maintenance, all writes (including legacy callbacks/checkout) receive
    retryable 503, never accepted/dropped; worker/Redis/DB drain is explicit.
    Actual reset/restore SQL is the separately reviewed owner adapter, bound to
    the exact app object allowlist, database OID and immutable encrypted backup.
    Never drop the database or unrelated objects. This coordinator is not an
    executable provisioning tool and performs no actual host operations itself.
    """
    validate(plan)
    require(approved_plan_sha256 == fingerprint(plan), "Exact owner plan approval required")
    with host.lock():
        require(not journal.exists(), "Existing fresh journal requires recovery")
        require(host.require_recovery_fence(plan) is True, "Ordinary automatic writer not fenced")
        require(host.verify_prepared(plan) is True, "Fresh candidate/backup/DB proof refused")
        require(host.verify_reset_scope(plan) is True, "Exact app reset scope refused")
        require(host.verify_no_customer_obligations(plan) is True,
                "Old customer/paid work unresolved")
        require(host.verify_new_write_fence(plan) is True, "New private candidate is writable")
        journal.begin(plan)
        try:
            require(host.enter_retryable_maintenance(plan) is True, "Maintenance fence not proven")
            journal.advance(plan,"prepared","maintenance")
            require(host.drain_and_stop_legacy_writers(plan) is True, "Legacy drain incomplete")
            require(host.verify_no_customer_obligations(plan) is True,
                    "Final obligation proof refused")
            require(host.verify_old_writers_stopped(plan) is True, "Old writers not stopped")
            require(host.verify_old_database_unchanged(plan) is True,
                    "Old DB backup/identity drift")
            journal.advance(plan,"maintenance","old-drained")
            require(host.verify_new_write_fence(plan) is True, "New writers not fenced")
            require(host.verify_reset_scope(plan) is True, "Exact app reset scope drift")
            journal.advance(plan,"old-drained","reset-authorized")
            journal.ensure_durable(plan,"reset-authorized")
            require(host.reset_application_schema(plan) is True,
                    "Application reset/bootstrap refused")
            require(host.verify_reset_identity_and_scope(plan) is True,
                    "Same database reset proof refused")
            journal.advance(plan,"reset-authorized","schema-reset")
            require(host.verify_new_private_runtime(plan) is True,
                    "New schema/roles/HTTPS proof refused")
            require(host.verify_current_candidate_receipt(plan) is True,
                    "Current main or image drift")
            require(host.switch_new_route_while_fenced(plan) is True, "First dual route failed")
            require(host.verify_new_write_fence(plan) is True, "New route opened prematurely")
            require(host.verify_new_route_and_database(plan) is True, "New route/DB pin mismatch")
            journal.advance(plan,"schema-reset","new-route-fenced")
            require(host.verify_current_candidate_receipt(plan) is True,
                    "Candidate drift before commit")
            journal.advance(plan,"new-route-fenced","committed")
            _forward_after_commit(host,journal,plan)
        except Exception:
            state = journal.read()["state"]
            if state == "committed":
                require(host.fence_new_writes_for_forward_recovery(plan) is True,
                        "Could not restore retryable new-route maintenance")
            elif state not in ("opened", "rolled-back", "rollback-authorized"):
                _restore_before_commit(host, journal, plan, state)
            raise
        return "opened"


def recover(host,journal):
    """Recover the exact persisted route under the existing writer lock."""
    with host.lock():
        record=journal.read()
        plan,state=record["plan"],record["state"]
        require(host.require_recovery_fence(plan) is True, "Recovery fence missing")
        require(host.verify_recovery_identity(plan) is True, "Fresh recovery identity drift")
        if state == "committed":
            try:
                _forward_after_commit(host, journal, plan)
            except Exception:
                require(host.fence_new_writes_for_forward_recovery(plan) is True,
                        "Could not restore retryable new-route maintenance")
                raise
            return "opened"
        if state == "rollback-authorized":
            _forward_after_rollback_authority(host,journal,plan)
            return "rolled-back"
        if state == "opened":
            require(host.verify_old_writers_stopped(plan) is True
                    and host.verify_new_route_and_database(plan) is True
                    and host.verify_new_public_health(plan) is True,
                    "Committed route needs forward recovery")
            return state
        if state == "rolled-back":
            require(host.verify_new_write_fence(plan) is True
                    and host.verify_old_public_health(plan) is True,
                    "Rolled-back route requires reconciliation")
            return state
        _restore_before_commit(host,journal,plan,state)
        return "rolled-back"
