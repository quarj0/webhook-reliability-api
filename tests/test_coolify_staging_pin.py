import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/ci/deploy-coolify-staging.sh"

FAKE_CURL = """
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
url = args[-1]
method = args[args.index('--request') + 1] if '--request' in args else 'GET'
trace = Path(os.environ['COOLIFY_TEST_TRACE'])
previous = trace.read_text().splitlines() if trace.exists() else []
with trace.open('a') as f:
    f.write(method + '\\n')

sha = os.environ['GITHUB_SHA']
mode = os.environ['COOLIFY_TEST_MODE']
uuid = 'mock-go-staging'
app = dict(uuid=uuid, git_branch='backend-dev',
           docker_compose_location='/docker-compose.go-staging.yml')

if method == 'PATCH':
    assert json.loads(args[args.index('--data') + 1])['git_commit_sha'] == sha
    sys.exit(22 if mode == 'http_failure' else 28)
elif method == 'POST':
    value = dict(deployments=[dict(resource_uuid=uuid, deployment_uuid='mock-deploy')])
elif url.endswith('/staging'):
    value = dict(name='staging', applications=[app])
elif url.endswith('/applications/' + uuid):
    value = app | dict(docker_compose_custom_start_command=None)
    if 'PATCH' in previous:
        value.update(git_commit_sha='b' * 40 if mode == 'wrong_sha' else sha,
                     settings=dict(is_auto_deploy_enabled=mode == 'auto_deploy'),
                     docker_compose_custom_start_command=(
                         f'docker compose --project-name {uuid} up -d && '
                         f'sh deploy/egress/enforce_worker_isolation.sh {uuid} --repair go'))
        if mode == 'missing_settings':
            del value['settings']
elif url.endswith('/deployments/mock-deploy'):
    value = dict(status='finished', commit=('b' * 40 if mode == 'finished_wrong_sha' else sha))
else:
    sys.exit(99)

payload = json.dumps(value)
if '--output' in args:
    Path(args[args.index('--output') + 1]).write_text(payload)
else:
    print(payload)
"""


FAKE_CLASSIFIER = """
import os
import sys
from pathlib import Path

assert sys.argv[1].endswith('/classify-staging-deploy.py')
assert sys.argv[2:] == ['approve-candidate']
assert os.environ['GITHUB_SHA'] == 'a' * 40
trace = Path(os.environ['COOLIFY_TEST_TRACE'])
previous = trace.read_text().splitlines() if trace.exists() else []
mode = os.environ['COOLIFY_TEST_MODE']
print('superseded' if mode == 'stale' and 'PATCH' in previous else 'current')
"""


@pytest.mark.skipif(not shutil.which("jq"), reason="Coolify deployment uses jq")
@pytest.mark.parametrize(("mode", "status", "expected", "deploys"), [
    ("applied", 0, "Verified the saved Go staging revision", 1),
    ("stale", 0, "Skipping stale go staging commit before deployment", 0),
    ("wrong_sha", 1, "Could not confirm the Go staging revision", 0),
    ("auto_deploy", 1, "Could not confirm the Go staging revision", 0),
    ("missing_settings", 1, "Could not confirm the Go staging revision", 0),
    ("http_failure", 1, "Could not confirm the go staging revision pin", 0),
    ("finished_wrong_sha", 1, "Coolify deployed a different revision", 1),
])
def test_go_staging_pin_with_unconfirmed_patch(tmp_path, mode, status, expected, deploys):
    curl = tmp_path / "curl"
    curl.write_text(f"#!{sys.executable}\n{FAKE_CURL}")
    curl.chmod(0o700)
    python = tmp_path / "python3"
    python.write_text(f"#!{sys.executable}\n{FAKE_CLASSIFIER}")
    python.chmod(0o700)
    trace = tmp_path / "requests"
    result = subprocess.run(
        ["bash", str(SCRIPT), "go"],
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "COOLIFY_TEST_MODE": mode,
            "COOLIFY_TEST_TRACE": str(trace),
            "COOLIFY_STAGING_TOKEN": "fake-token",
            "COOLIFY_GO_STAGING_READ_TOKEN": "fake-read-token",
            "GH_TOKEN": "fake-github-token",
            "GITHUB_API_URL": "https://github.example.test",
            "GITHUB_REPOSITORY": "fixture/staging",
            "GITHUB_SHA": "a" * 40,
        },
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == status, result.stdout + result.stderr
    assert expected in result.stdout
    requests = trace.read_text().splitlines()
    assert requests.count("PATCH") == 1
    assert requests.count("POST") == deploys


MANIFEST_STEP = "Verify and publish exact staging image digests to the job summary"


def backend_dev_workflow():
    path = SCRIPT.parents[2] / ".github/workflows/backend-dev-ci.yml"
    return yaml.safe_load(path.read_text())["jobs"]


@pytest.mark.parametrize("fault", [
    None, "missing", "bad_json", "duplicate", "wrong_sha", "wrong_run", "wrong_attempt",
    "extra_role", "wrong_repo", "short_digest", "string_images",
])
def test_staging_image_summary_requires_exact_manifest(tmp_path, fault):
    step = next(item for item in backend_dev_workflow()["docker"]["steps"]
                if item.get("name") == MANIFEST_STEP)
    summary = tmp_path / "summary.md"
    manifest = tmp_path / "hookstride-staging-images.json"
    roles = ("django", "django-egress", "go", "go-sync", "go-egress")
    data = {
        "commit": "a" * 40, "run_id": "123", "run_attempt": "2",
        "images": {
            role: f"ghcr.io/quarj0/hookstride-staging-{role}@sha256:{'b' * 64}"
            for role in roles
        },
    }
    match fault:
        case "wrong_sha":
            data["commit"] = "c" * 40
        case "wrong_run":
            data["run_id"] = "999"
        case "wrong_attempt":
            data["run_attempt"] = "1"
        case "extra_role":
            data["images"]["other"] = data["images"]["go"]
        case "wrong_repo":
            data["images"]["go"] = data["images"]["go-sync"]
        case "short_digest":
            data["images"]["go"] = data["images"]["go"][:-1]
        case "string_images":
            data["images"] = "go"
    payload = json.dumps(data)
    if fault == "bad_json":
        payload = "{"
    if fault == "duplicate":
        payload = '{"run_id": "untrusted", ' + payload[1:]
    if fault != "missing":
        manifest.write_text(payload)
    result = subprocess.run(
        ("bash", "-ec", step["run"]), check=False, capture_output=True, text=True,
        env={
            **os.environ, "RUNNER_TEMP": str(tmp_path), "GITHUB_STEP_SUMMARY": str(summary),
            "GITHUB_SHA": "a" * 40, "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2",
        },
    )
    if fault is None:
        assert result.returncode == 0, result.stderr
        content = summary.read_text()
        assert "not deployment or rollout evidence" in content
        _, rendered, _ = content.split("```")
        assert json.loads(rendered.removeprefix("json\n")) == data
    else:
        assert result.returncode != 0
        assert not summary.exists()


def test_staging_image_only_zip_upload_is_optional():
    jobs = backend_dev_workflow()
    steps = jobs["docker"]["steps"]
    build = next(i for i, step in enumerate(steps) if step.get("name", "").startswith(
        "Build and verify isolated dev image"
    ))
    report = next(i for i, step in enumerate(steps) if step.get("name") == MANIFEST_STEP)
    upload = next(i for i, step in enumerate(steps) if step.get("id") ==
                  "staging_image_manifest_upload")
    assert build < report < upload
    assert steps[report]["if"] == steps[upload]["if"]
    assert [i for i, step in enumerate(steps) if step.get("continue-on-error")] == [upload]
    assert "docker" in jobs["deploy-staging"]["needs"]


def test_hosted_django_deploy_preserves_staging_gates():
    job = backend_dev_workflow()["deploy-staging"]
    assert job["runs-on"] == "ubuntu-24.04"
    assert job["environment"] == "staging"
    assert job["env"]["STAGING_DJANGO_AUTO_DEPLOY"] == "true"
    assert set(job["needs"]) == {"api", "docker", "classify-staging-push", "organization-postgres"}
    assert "refs/heads/backend-dev" in job["if"]
    assert "HOOKSTRIDE_STAGING_CUTOVER_REHEARSAL" in job["if"]
    assert "outputs.kind == 'runtime'" in job["if"]
    steps = job["steps"]
    verify = next(i for i, step in enumerate(steps) if step.get("id") == "verify")
    deploy = next(i for i, step in enumerate(steps) if step.get("run") ==
                  "bash scripts/ci/deploy-coolify-staging.sh django")
    assert verify < deploy
    assert steps[deploy]["if"] == (
        "steps.verify.outputs.deploy == 'true' && env.STAGING_DJANGO_AUTO_DEPLOY == 'true'"
    )
    assert steps[deploy]["env"]["COOLIFY_STAGING_TOKEN"] == "${{ secrets.COOLIFY_STAGING_TOKEN }}"
    go_deploy = next(i for i, step in enumerate(steps) if step.get("run") ==
                     "bash scripts/ci/deploy-coolify-staging.sh go")
    assert verify < deploy < go_deploy
    assert job["env"]["STAGING_GO_AUTO_DEPLOY"] == "true"
    assert "dev-go-acceptance.yml" in steps[verify]["run"]
    assert steps[go_deploy]["if"] == (
        "steps.verify.outputs.deploy == 'true' && env.STAGING_DJANGO_AUTO_DEPLOY == 'true'"
        " && env.STAGING_GO_AUTO_DEPLOY == 'true'"
    )
    assert not steps[go_deploy].get("continue-on-error")


@pytest.mark.parametrize("suffix", ["", ".registry"])
def test_go_api_provisions_private_studio_listener(suffix):
    manifest = SCRIPT.parents[2] / f"docker-compose.go-staging{suffix}.yml"
    api = yaml.safe_load(manifest.read_text())["services"]["go-api"]
    env = api["environment"]
    assert env["HOOKSTRIDE_GO_PROJECT_ADMISSION"] == "1"
    assert env["HOOKSTRIDE_GO_STUDIO_LISTEN_ADDR"] == "0.0.0.0:8092"
    for key in ("HOOKSTRIDE_GO_FLEET_TARGET_ID", "HOOKSTRIDE_GO_STUDIO_VERIFICATION_KEYS"):
        assert key in env[key]
    assert "hookstride-go-dashboard" in api["networks"]["dashboard"]["aliases"]
    assert "8092" not in str(api.get("ports", [])) + str(api.get("labels", {}))
