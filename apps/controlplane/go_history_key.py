import re
from hashlib import sha256
from uuid import UUID


def history_key_digest(token: str, project_id: UUID) -> bytes:
    if not re.fullmatch(r"whdr_[0-9a-f]{64}", token):
        raise ValueError(
            "Set HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN to whdr_ and 64 lowercase hex digits."
        )
    return sha256(f"{token}\0{project_id}".encode("ascii")).digest()


def sync_history_key(cursor, project_id: UUID, digest: bytes | None) -> None:
    if digest is None:
        cursor.execute(
            "DELETE FROM hookstride_data.dashboard_read_keys WHERE project_id = %s", (project_id,)
        )
        return
    cursor.execute(
        """INSERT INTO hookstride_data.dashboard_read_keys (project_id, digest)
           VALUES (%s, %s)
           ON CONFLICT (project_id) DO UPDATE SET digest = EXCLUDED.digest
           WHERE dashboard_read_keys.digest IS DISTINCT FROM EXCLUDED.digest""",
        (project_id, digest),
    )
