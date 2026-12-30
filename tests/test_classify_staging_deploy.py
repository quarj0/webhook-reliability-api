import importlib.util
import subprocess
from pathlib import Path

import pytest

PATH = Path(__file__).parents[1] / "scripts/ci/classify-staging-deploy.py"
SPEC = importlib.util.spec_from_file_location("classify_staging_deploy", PATH)
classifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(classifier)


@pytest.mark.parametrize(
    "paths",
    [
        [b".github/workflows/backend-dev-ci.yml",
         b"tests/test_classify_staging_deploy.py", b".github/workflows/ci.yml",
         b"scripts/ci/deploy-coolify-staging.sh", b"tests/test_coolify_staging_pin.py"],
        [b"scripts/staging_traefik_release.py", b"tests/test_staging_traefik_release.py"],
        [b"scripts/staging_tcp_drain_evidence.py", b"tests/test_staging_tcp_drain_evidence.py"],
        [b"scripts/staging_coolify_readiness_evidence.py",
         b"tests/test_staging_coolify_readiness_evidence.py"],
        [b"docs/STAGING_API_IMAGE_ROLLING_PILOT.md", b"tests/test_staging_api_image_contract.py"],
        [b"deploy/staging-pilot/redis-network.compose.yml", b"docs/STAGING_API_PILOT_NETWORK.md",
         b"tests/test_staging_pilot_network_contract.py"],
    ],
)
def test_guard_and_both_tooling_prs_skip_deploy(paths):
    assert classifier.classify(b"".join(b"M\0" + path + b"\0" for path in paths)) == "tooling"


def test_runtime_and_mixed_changes_still_deploy():
    assert classifier.classify(b"M\0apps/webhooks/models.py\0") == "runtime"
    assert classifier.classify(b"M\0dataplane/http.go\0") == "runtime"
    assert classifier.classify(b"M\0dataplane/schema.sql\0") == "runtime"
    assert classifier.classify(b"M\0scripts/ci/classify-staging-deploy.py\0") == "runtime"
    assert classifier.classify(
        b"A\0scripts/staging_traefik_release.py\0D\0docker-compose.coolify.staging.yml\0"
    ) == "runtime"
    assert classifier.classify(b"M\0scripts/staging_traefik_release.py\n\xff\0") == "runtime"
    neighbor = b"A\0scripts/staging_coolify_readiness_evidence_v2.py\0"
    assert classifier.classify(neighbor) == "runtime"
    assert classifier.classify(b"A\0tests/test_staging_api_image_contract_extra.py\0") == "runtime"


@pytest.mark.parametrize("runtime", [
    b"deploy/staging-pilot/redis-network-v2.compose.yml",
    b"docker-compose.coolify.staging.registry.yml",
    b"docker-compose.coolify.staging.yml",
    b"docker-compose.go-staging.registry.yml",
    b"docker-compose.coolify.yml",
    b"apps/destinations/models.py",
])
def test_pilot_overlay_does_not_hide_runtime_or_neighbor_changes(runtime):
    actual_overlay = b"A\0deploy/staging-pilot/redis-network.compose.yml\0"
    assert classifier.classify(actual_overlay + b"M\0" + runtime + b"\0") == "runtime"


@pytest.mark.parametrize("invalid", [
    b"", b"M\0", b"M\0somefile", b"R100\0a\0b\0", b"T\0a\0", b"M\0a\0D\0a\0",
])
def test_ambiguity_never_yields_a_deploy_classification(invalid):
    with pytest.raises(ValueError):
        classifier.classify(invalid)


def test_real_git_diff_uses_tree_not_commits_array_or_merge_shape(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        result = subprocess.run(("git", *args), check=True, capture_output=True)
        return result.stdout.strip().decode()

    git("init", "-b", "backend-dev")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    runtime = Path("app.py")
    runtime.write_text("first")
    git("add", ".")
    git("commit", "-m", "base")
    before = git("rev-parse", "HEAD")

    operator = Path("scripts/staging_api_release.py")
    operator.parent.mkdir()
    operator.write_text("operator tool")
    git("add", ".")
    git("commit", "-m", "tooling squash")
    tooling = git("rev-parse", "HEAD")
    event = {"before": before, "after": tooling, "ref": classifier.REF, "forced": False,
             "commits": []}
    assert classifier.classify_push(event, tooling, classifier.REF) == "tooling"

    runtime.write_text("change")
    weird_runtime = Path("file with\ttab\nand newline")
    weird_runtime.write_text("another change")
    git("add", ".")
    git("commit", "-m", "runtime")
    after = git("rev-parse", "HEAD")
    assert classifier.classify_push({**event, "after": after}, after, classifier.REF) == "runtime"
    for invalid in ({"before": "0" * 40}, {"after": tooling}, {"forced": True},
                    {"ref": "refs/heads/main"}, {"before": after}):
        with pytest.raises(ValueError):
            classifier.classify_push({**event, "after": after, **invalid}, after, classifier.REF)

    git("mv", str(operator), "scripts/staging_traefik_release.py")
    git("commit", "-m", "rename")
    rename = git("rev-parse", "HEAD")
    renamed_event = {**event, "before": after, "after": rename}
    assert classifier.classify_push(renamed_event, rename, classifier.REF) == "tooling"

    # Both sides matter even if one is on the tooling allowlist.
    git("mv", "scripts/staging_traefik_release.py", "runtime-tool.py")
    git("commit", "-m", "rename tooling to runtime")
    runtime_rename = git("rev-parse", "HEAD")
    renamed_event = {**event, "before": rename, "after": runtime_rename}
    assert classifier.classify_push(renamed_event, runtime_rename, classifier.REF) == "runtime"
    git("mv", "runtime-tool.py", "scripts/staging_traefik_release.py")
    git("commit", "-m", "rename runtime to tooling")
    tooling_rename = git("rev-parse", "HEAD")
    renamed_event = {**event, "before": runtime_rename, "after": tooling_rename}
    assert classifier.classify_push(renamed_event, tooling_rename, classifier.REF) == "runtime"


def test_candidate_survives_tooling_but_not_new_runtime_or_wrong_sha(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        result = subprocess.run(("git", *args), check=True, capture_output=True)
        return result.stdout.strip().decode()

    def commit(filename, text):
        path = Path(filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        git("add", ".")
        git("commit", "-m", text)
        return git("rev-parse", "HEAD")

    git("init", "-b", "backend-dev")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    before = commit("runtime.py", "prior runtime")
    a = commit("runtime.py", "verified runtime A")
    b = commit("scripts/staging_tcp_drain_evidence.py", "tooling B")
    git("revert", "--no-edit", b)
    reverted = git("rev-parse", "HEAD")
    c = commit("runtime.py", "new runtime C")
    d = commit("tests/test_staging_traefik_release.py", "tooling D")
    e = commit("scripts/staging_coolify_readiness_evidence.py", "readonly evidence E")
    f = commit("docs/STAGING_API_IMAGE_ROLLING_PILOT.md", "rolling image guide F")
    g = commit("deploy/staging-pilot/redis-network.compose.yml", "optional pilot Redis overlay G")
    git("checkout", "--detach", a)
    assert classifier.deployment_candidate(a, a) == "current"
    assert classifier.deployment_candidate(a, b) == "current"
    assert classifier.deployment_candidate(a, reverted) == "current"
    git("checkout", "--detach", reverted)
    event = {"before": a, "after": reverted, "ref": classifier.REF, "forced": False}
    with pytest.raises(ValueError, match="Missing or malformed"):
        classifier.classify_push(event, reverted, classifier.REF)
    git("checkout", "--detach", a)
    assert classifier.deployment_candidate(a, c) == "superseded"
    assert classifier.deployment_candidate(a, d) == "superseded"
    assert classifier.deployment_candidate(a, f) == "superseded"
    assert classifier.deployment_candidate(a, g) == "superseded"
    with pytest.raises(ValueError, match="Checked out revision"):
        classifier.deployment_candidate(b, b)
    with pytest.raises(subprocess.CalledProcessError):
        classifier.deployment_candidate(a, before)
    with pytest.raises(ValueError, match="Invalid"):
        classifier.deployment_candidate(a, "0" * 40)
    git("checkout", "--detach", c)
    assert classifier.deployment_candidate(c, d) == "current"
    assert classifier.deployment_candidate(c, e) == "current"
    assert classifier.deployment_candidate(c, f) == "current"
    assert classifier.deployment_candidate(c, g) == "current"


def test_general_ci_ignores_only_cancelled_duplicate_runs():
    sha = "a" * 40

    def run(number, conclusion, status="completed"):
        return {
            "head_sha": sha, "head_branch": "backend-dev", "event": "push",
            "run_number": number, "run_attempt": 1,
            "status": status, "conclusion": conclusion,
        }

    passed = run(1, "success")
    cancelled = run(2, "cancelled")
    assert classifier.general_ci_result({"workflow_runs": [cancelled, passed]}, sha) == "success"
    assert classifier.general_ci_result({"workflow_runs": [cancelled]}, sha) == "waiting"
    for blocked in (run(3, "failure"), run(3, "timed_out")):
        assert classifier.general_ci_result(
            {"workflow_runs": [passed, blocked, cancelled]}, sha,
        ) == "failure"
    assert classifier.general_ci_result(
        {"workflow_runs": [passed, run(3, None, "in_progress")]}, sha,
    ) == "waiting"
    with pytest.raises(ValueError):
        classifier.general_ci_result(
            {"workflow_runs": [{**passed, "head_sha": "b" * 40}]}, sha,
        )


def test_enabling_staging_deployment_validates_current_runtime(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.run(
            ("git", *args), check=True, capture_output=True,
        ).stdout.strip().decode()

    git("init", "-b", "backend-dev")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    workflow = Path(classifier.STAGING_WORKFLOW.decode("ascii"))
    workflow.parent.mkdir(parents=True)

    def commit(text):
        workflow.write_text(text)
        git("add", ".")
        git("commit", "-m", "staging policy fixture")
        return git("rev-parse", "HEAD")

    disabled = "jobs:\n  deploy-staging:\n    env:\n"
    enabled = disabled + classifier.AUTO_DEPLOY_MARKER.decode("ascii") + "\n"
    a = commit(disabled)
    b = commit(enabled)
    c = commit(enabled + "# ordinary tooling edit\n")
    d = commit(disabled + "# disabled again\n")

    def classify_push(before, after):
        git("checkout", "--detach", after)
        event = {"before": before, "after": after, "ref": classifier.REF, "forced": False}
        return classifier.classify_push(event, after, classifier.REF)

    assert classify_push(a, b) == "runtime"
    assert classify_push(b, c) == "tooling"
    assert classify_push(c, d) == "tooling"
    go_enabled = enabled + classifier.GO_AUTO_DEPLOY_MARKER.decode("ascii") + "\n"
    e = commit(enabled)
    f = commit(go_enabled)
    g = commit(enabled)
    assert classify_push(e, f) == "runtime"
    assert classify_push(f, g) == "tooling"
    git("checkout", "--detach", e)
    assert classifier.deployment_candidate(e, f) == "superseded"
    git("checkout", "--detach", a)
    assert classifier.deployment_candidate(a, b) == "superseded"
    git("checkout", "--detach", b)
    assert classifier.deployment_candidate(b, c) == "current"
    assert classifier.deployment_candidate(b, d) == "superseded"


def test_staging_push_trigger_covers_go_and_deployment_runtime():
    # Test the actual push-path block, not merely an occurrence elsewhere in
    # the workflow: a missing trigger cannot be repaired by the classifier.
    workflow = (
        Path(__file__).parents[1] / classifier.STAGING_WORKFLOW.decode("ascii")
    ).read_text()
    push = workflow.split("  push:\n", 1)[1].split("  workflow_dispatch:", 1)[0]
    for path in (
        "dataplane/**", "apps/**", "config/**", "manage.py", ".dockerignore",
        "scripts/ci/classify-staging-deploy.py",
        "scripts/ci/deploy-coolify-staging.sh",
    ):
        assert f"      - '{path}'" in push.splitlines()


def test_go_trigger_repair_reclassifies_tooling_only_push(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.run(
            ("git", *args), check=True, capture_output=True,
        ).stdout.strip().decode()

    git("init", "-b", "backend-dev")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    workflow = Path(classifier.STAGING_WORKFLOW.decode("ascii"))
    workflow.parent.mkdir(parents=True)

    def commit(paths):
        workflow.write_text(paths)
        git("add", ".")
        git("commit", "-m", "staging Go trigger fixture")
        return git("rev-parse", "HEAD")

    missing = "on:\n  push:\n    paths:\n      - 'apps/**'\n"
    old = commit(missing)
    repaired = commit(missing + classifier.GO_RUNTIME_TRIGGER_MARKER.decode("ascii") + "\n")
    event = {"before": old, "after": repaired, "ref": classifier.REF, "forced": False}
    assert classifier.classify_push(event, repaired, classifier.REF) == "runtime"
    git("checkout", "--detach", old)
    assert classifier.deployment_candidate(old, repaired) == "superseded"
