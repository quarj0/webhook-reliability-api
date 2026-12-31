"""Render the candidate publisher body for isolated review. Never connects to PostgreSQL."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "dataplane"
START = "CREATE FUNCTION hookstride_data.publish_commissioned_workspace_config("
END = "\nREVOKE ALL ON FUNCTION hookstride_data.publish_commissioned_workspace_config("
ANCHOR = "    END LOOP;\n    -- Single-use witness:"
RECEIPTS = """
        -- The source rows are locked and their staged fingerprint was rechecked.
        -- Missing active configuration must never count as a confirmed pause.
        DELETE FROM hookstride_data.source_publication_receipts
        WHERE project_id = scoped_project;
        INSERT INTO hookstride_data.source_publication_receipts
            (project_id,source_id,generation,handoff,revision,paused)
        SELECT p.id,s.id,p.config_generation,expected_handoff,s.updated_at,NOT s.is_active
        FROM public.ingress_incomingsource s
        JOIN hookstride_data.projects p ON p.id=s.project_id
        LEFT JOIN hookstride_data.inbound_source_configs c
          ON c.project_id=p.id AND c.id=s.id
        WHERE p.id=scoped_project AND (s.go_managed OR s.provider='shopify')
          AND ((s.is_active AND c.expires_at=lease_until AND c.commit_proof_digest IS NOT NULL)
            OR (NOT s.is_active AND c.id IS NULL));
"""


def render():
    sql = (ROOT / "production_publisher_configuration.sql").read_text()
    body = sql[sql.index(START):sql.index(END)]
    if body.count(ANCHOR) != 1 or "public.ingress_incomingsource" not in body:
        raise ValueError("Review updated source locking and publisher inventory.")
    return body.replace(START, START.replace("CREATE ", "CREATE OR REPLACE "), 1).replace(
        ANCHOR, RECEIPTS + ANCHOR,
    )


if __name__ == "__main__":
    print(render())
