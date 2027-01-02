"""Render the review-only V3 activation candidate. No database access."""

from pathlib import Path

ROOT = Path(__file__).parent
METRICS = "hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer)"
OBSERVATION = "hookstride_data.api_observation_v3(bytea,uuid,text,text[],boolean)"


def render():
    source = (ROOT / "production_dashboard_reads_v3_activation.sql").read_text()
    # Inventory, excluded roles, revoke and API-only grant must move together.
    anchors = [
        f"    ('{METRICS}'),",
        f"            to_regprocedure('{METRICS}'),",
        f" {METRICS},",
        f" {METRICS},",
    ]
    lines = []
    for line in source.splitlines():
        lines.append(line)
        if METRICS in line:
            if not anchors or line != anchors.pop(0):
                raise ValueError("Review the changed V3 role inventory")
            lines.append(line.replace(METRICS, OBSERVATION))
    if anchors or OBSERVATION in source:
        raise ValueError("Review the changed V3 activation contract")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(render(), end="")
