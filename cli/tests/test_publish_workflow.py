"""The CLI package publish authorization is distinct from external announcements."""
from pathlib import Path


def test_discord_announcement_requires_separate_opt_in_and_still_uses_trusted_publishing():
    workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/publish-hookstride-cli.yml").read_text()
    inputs = workflow.split("      announce_discord:", 1)[1].split("\npermissions:", 1)[0]
    assert "type: boolean" in inputs and "default: false" in inputs
    announce = workflow.split("\n  announce:", 1)[1]
    assert "if: needs.publish.result == 'success' && inputs.announce_discord == true" in announce
    assert "environment:\n      name: pypi" in workflow
    assert "id-token: write" in workflow
    assert "uv publish --trusted-publishing always dist/*" in workflow
