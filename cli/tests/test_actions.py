"""Confirmation protocol tests for the terminal adapter; no live account requests."""

import json

from typer.testing import CliRunner

from hookstride_cli import console
from hookstride_cli import main as cli

runner = CliRunner()
PROJECT = "11111111-1111-4111-8111-111111111111"
APPROVAL = "22222222-2222-4222-8222-222222222222"


def setup(monkeypatch, tmp_path):
    source = tmp_path / "action.json"
    source.write_text(json.dumps({"destination_id": PROJECT}))
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "settings.json"))
    calls = []

    def request(_session, path, **kwargs):
        calls.append((path, kwargs))
        if path.endswith("/preview/"):
            return {"approval_id": APPROVAL, "preview": {"event_units": 1, "effect": "Send a test"}}
        return {"success": True, "result": {"id": PROJECT, "status": "pending"}}

    monkeypatch.setattr(cli, "_request", request)
    return source, calls


def test_actions_apply_previews_then_confirms_exact_body_once(monkeypatch, tmp_path):
    source, calls = setup(monkeypatch, tmp_path)
    result = runner.invoke(
        cli.app,
        [
            "--project",
            PROJECT,
            "--json",
            "actions",
            "apply",
            "event.test",
            "--input-file",
            str(source),
            "--confirm",
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["status"] == "pending"
    assert [p for p, _ in calls] == [
        "/control/v1/support/project-actions/preview/",
        "/control/v1/support/project-actions/confirm/",
    ]
    body = calls[0][1]["json_body"]
    assert body["project_id"] == PROJECT
    assert calls[1][1]["json_body"] == {**body, "approval_id": APPROVAL}
    assert calls[0][1]["method"] == calls[1][1]["method"] == "POST"
    assert not (tmp_path / "settings.json").exists()


def test_json_without_explicit_confirmation_performs_no_action(monkeypatch, tmp_path):
    source, calls = setup(monkeypatch, tmp_path)
    result = runner.invoke(
        cli.app,
        [
            "--project",
            PROJECT,
            "--json",
            "actions",
            "apply",
            "event.test",
            "--input-file",
            str(source),
        ],
    )
    assert result.exit_code != 0
    assert len(calls) == 1 and calls[0][0].endswith("/preview/")


def test_declined_prompt_and_preview_only_never_confirm(monkeypatch, tmp_path):
    source, calls = setup(monkeypatch, tmp_path)
    args = ["--project", PROJECT, "actions"]
    assert (
        runner.invoke(
            cli.app, [*args, "preview", "event.test", "--input-file", str(source)]
        ).exit_code
        == 0
    )
    result = runner.invoke(
        cli.app, [*args, "apply", "event.test", "--input-file", str(source)], input="n\n"
    )
    assert result.exit_code == 0, result.output
    assert "No action performed" in result.stdout
    assert all(path.endswith("/preview/") for path, _ in calls)


def test_first_project_creation_has_workspace_payload_without_project_selection(
    monkeypatch, tmp_path
):
    source, calls = setup(monkeypatch, tmp_path)
    source.write_text(json.dumps({"account_id": PROJECT, "name": "First", "slug": "first"}))
    result = runner.invoke(
        cli.app, ["actions", "apply", "project.create", "--input-file", str(source), "--confirm"]
    )
    assert result.exit_code == 0, result.output
    assert calls[0][1]["json_body"]["project_id"] is None
    assert calls[0][1]["json_body"]["payload"]["account_id"] == PROJECT


def test_invalid_or_oversized_payload_is_rejected_before_network(monkeypatch, tmp_path):
    source, calls = setup(monkeypatch, tmp_path)
    for content in ["[]", '{"a":NaN}', "x" * 10001]:
        source.write_text(content)
        result = runner.invoke(
            cli.app,
            ["--project", PROJECT, "actions", "preview", "event.test", "--input-file", str(source)],
        )
        assert result.exit_code != 0
    assert calls == []


def test_action_names_cannot_select_arbitrary_api_paths_and_history_stays_private(
    monkeypatch, tmp_path
):
    source, calls = setup(monkeypatch, tmp_path)
    result = runner.invoke(
        cli.app,
        [
            "--project",
            PROJECT,
            "actions",
            "preview",
            "../../billing/checkout",
            "--input-file",
            str(source),
        ],
    )
    assert result.exit_code == 0
    assert calls[0][0] == "/control/v1/support/project-actions/preview/"
    assert console._history_safe("actions list")
    assert not console._history_safe(
        "actions apply event.test --input-file /private/payload.json --confirm"
    )


def test_actions_listing_does_not_dump_snapshot_or_key_metadata(monkeypatch):
    monkeypatch.setattr(
        cli,
        "_request",
        lambda *a, **kw: {
            "available_actions": ["event.test"],
            "api_keys": [{"masked_key": "masked-private"}],
        },
    )
    result = runner.invoke(cli.app, ["--project", PROJECT, "--json", "actions", "list"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"actions": ["event.test"]}
    assert "masked-private" not in result.stdout
