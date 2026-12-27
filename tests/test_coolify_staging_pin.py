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
    f.write(method + ' ' + url + '\\n')

sha = os.environ['GITHUB_SHA']
mode = os.environ['COOLIFY_TEST_MODE']
uuid = 'mock-go-staging'
django = 'axsrfycxktwbug2rufla5wyh'
app = dict(uuid=uuid, git_branch='backend-dev',
           docker_compose_location='/docker-compose.go-staging.yml')
django_app = dict(uuid=django, git_branch='backend-dev',
                  docker_compose_location='/docker-compose.coolify.staging.yml',
                  git_commit_sha='b' * 40 if mode == 'pair_wrong_pin' else sha,
                  settings=dict(is_auto_deploy_enabled=False))

if method == 'PATCH':
    assert json.loads(args[args.index('--data') + 1])['git_commit_sha'] == sha
    if url.endswith('/applications/' + django):
        value = django_app
    else:
        if mode == 'http_failure':
            sys.exit(22)
        if mode in ('applied','stale','wrong_sha','auto_deploy','missing_settings',
                    'finished_wrong_sha'):
            sys.exit(28)
        value = app
elif method == 'POST':
    resource = url.split('uuid=')[-1]
    value = dict(deployments=[dict(resource_uuid=resource, deployment_uuid=(
        'mock-django' if resource == django else 'mock-deploy'))])
elif url.endswith('/staging'):
    value = dict(name='staging', applications=[app])
elif '/deployments/applications/' in url:
    resource = url.split('/deployments/applications/')[-1].split('?')[0]
    status = 'finished'
    if (resource == django and mode == 'active_pair') or (resource == uuid and mode == 'active_go'):
        status = 'in_progress'
    if resource == django and mode == 'unknown_pair':
        status = 'unrecognized'
    if resource == django and mode == 'prior_terminal_failure':
        status = 'failed'
    value = dict(count=2 if mode == 'incomplete_history' else 1,
                 deployments=[dict(deployment_uuid='history-' + resource, status=status)])
    if mode in ('second_page_active', 'duplicate_page', 'paginated_idle') and resource == django:
        offset = int(url.split('skip=')[-1].split('&')[0])
        if offset == 0:
            rows = [dict(deployment_uuid=f'old-{i}', status='finished') for i in range(100)]
        else:
            rows = [dict(deployment_uuid='old-0' if mode == 'duplicate_page' else 'old-100',
                         status='queued' if mode == 'second_page_active' else 'finished')]
        value = dict(count=101, deployments=rows)
elif url.endswith('/applications/' + django):
    value = django_app.copy()
    if any(line == 'PATCH ' + url for line in previous):
        if mode == 'django_success_wrong_sha':
            value['git_commit_sha'] = 'b' * 40
        if mode == 'django_success_auto':
            value['settings'] = dict(is_auto_deploy_enabled=True)
elif url.endswith('/applications/' + uuid):
    value = app | dict(docker_compose_custom_start_command=None)
    if any(line == 'PATCH ' + url for line in previous):
        wrong_sha = mode in ('wrong_sha','go_success_wrong_sha')
        auto = mode in ('auto_deploy','go_success_auto')
        value.update(git_commit_sha='b' * 40 if wrong_sha else sha,
                     settings=dict(is_auto_deploy_enabled=auto),
                     docker_compose_custom_start_command=(
                         f'docker compose --project-name {uuid} up -d && '
                         f'sh deploy/egress/enforce_worker_isolation.sh {uuid} --repair go'))
        if mode == 'missing_settings':
            del value['settings']
elif url.endswith('/deployments/mock-django'):
    value = dict(status='failed' if mode == 'django_failed' else 'finished',
                 commit='b' * 40 if mode == 'pair_wrong_receipt' else sha)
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
django = 'axsrfycxktwbug2rufla5wyh'
stale = ((mode == 'stale' and any(line.startswith('PATCH ') for line in previous)) or
         (mode == 'before_first' and any(line.startswith('PATCH ') and
                                        line.endswith('/applications/' + django)
                                        for line in previous)) or
         (mode == 'stale_during_list' and any(line.startswith('PATCH ') for line in previous) and
          any('/deployments/applications/' in line for line in previous[
              next(i for i, line in enumerate(previous) if line.startswith('PATCH ')):])) or
         (mode == 'during_django' and any(line.startswith('POST ') and
                                           line.endswith('uuid=' + django) for line in previous)) or
         (mode == 'during_go' and any(line.startswith('PATCH ') and
                                      line.endswith('/applications/mock-go-staging')
                                      for line in previous)))
print('superseded' if stale else 'current')
"""


@pytest.mark.skipif(not shutil.which("jq"), reason="Coolify deployment uses jq")
@pytest.mark.parametrize(("mode", "status", "expected", "deploys"), [
    ("applied", 0, "Verified the saved Go staging revision", 1),
    ("stale", 0, "Completing already-started exact staging pair", 1),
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
            "STAGING_PAIR_DJANGO_REVISION": "a" * 40,
            "STAGING_PAIR_DJANGO_DEPLOYMENT": "mock-django",
        },
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == status, result.stdout + result.stderr
    assert expected in result.stdout
    requests = [line.split(" ", 1)[0] for line in trace.read_text().splitlines()]
    assert requests.count("PATCH") == 1
    assert requests.count("POST") == deploys


@pytest.mark.skipif(not shutil.which("jq"), reason="Coolify deployment uses jq")
@pytest.mark.parametrize(("mode", "django_ok", "go_ok", "mutations"), [
    ("before_first", True, False, ["PATCH-django"]),
    ("stale_during_list", True, False, ["PATCH-django"]),
    ("django_success_wrong_sha", False, False, ["PATCH-django"]),
    ("django_success_auto", False, False, ["PATCH-django"]),
    ("go_success_wrong_sha", True, False, ["PATCH-django", "POST-django", "PATCH-go"]),
    ("go_success_auto", True, False, ["PATCH-django", "POST-django", "PATCH-go"]),
    ("during_django", True, True, ["PATCH-django", "POST-django", "PATCH-go", "POST-go"]),
    ("during_go", True, True, ["PATCH-django", "POST-django", "PATCH-go", "POST-go"]),
    ("django_failed", False, False, ["PATCH-django", "POST-django"]),
    ("active_pair", False, False, []),
    ("active_go", False, False, []),
    ("second_page_active", False, False, []),
    ("duplicate_page", False, False, []),
    ("paginated_idle", True, True, ["PATCH-django", "POST-django", "PATCH-go", "POST-go"]),
    ("unknown_pair", False, False, []),
    ("incomplete_history", False, False, []),
    ("prior_terminal_failure", True, True,
     ["PATCH-django", "POST-django", "PATCH-go", "POST-go"]),
])
def test_native_deploy_pair_survives_new_push_but_not_failure(
    tmp_path, mode, django_ok, go_ok, mutations,
):
    curl = tmp_path / "curl"
    curl.write_text(f"#!{sys.executable}\n{FAKE_CURL}")
    curl.chmod(0o700)
    python = tmp_path / "python3"
    python.write_text(f"#!{sys.executable}\n{FAKE_CLASSIFIER}")
    python.chmod(0o700)
    trace = tmp_path / "requests"
    receipt = tmp_path / "django-output"
    receipt.touch()
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "COOLIFY_TEST_MODE": mode,
        "COOLIFY_TEST_TRACE": str(trace),
        "COOLIFY_STAGING_TOKEN": "fake-token",
        "COOLIFY_GO_STAGING_READ_TOKEN": "fake-read-token",
        "GH_TOKEN": "fake-github-token",
        "GITHUB_SHA": "a" * 40,
        "GITHUB_OUTPUT": str(receipt),
        "STAGING_PAIR_DJANGO_REVISION": "",
        "STAGING_PAIR_DJANGO_DEPLOYMENT": "",
    }
    django = subprocess.run(
        ["bash", str(SCRIPT), "django"], env=env, capture_output=True,
        text=True, timeout=20, check=False,
    )
    assert (django.returncode == 0) is django_ok, django.stdout + django.stderr
    outputs = dict(line.split("=", 1) for line in receipt.read_text().splitlines())
    django_published = go_ok or mode in {"go_success_wrong_sha", "go_success_auto"}
    assert bool(outputs) is django_published
    env["STAGING_PAIR_DJANGO_REVISION"] = outputs.get("revision", "")
    env["STAGING_PAIR_DJANGO_DEPLOYMENT"] = outputs.get("deployment", "")
    go = subprocess.run(
        ["bash", str(SCRIPT), "go"], env=env, capture_output=True,
        text=True, timeout=20, check=False,
    )
    assert (go.returncode == 0) is go_ok, go.stdout + go.stderr
    actual = []
    for line in trace.read_text().splitlines():
        method, url = line.split(" ", 1)
        if method in {"PATCH", "POST"}:
            actual.append(method + ("-go" if url.endswith("mock-go-staging") else "-django"))
    assert actual == mutations


@pytest.mark.skipif(not shutil.which("jq"), reason="Coolify deployment uses jq")
@pytest.mark.parametrize("mode", ["pair_wrong_pin", "pair_wrong_receipt"])
def test_go_reverifies_django_pair_before_any_provider_mutation(tmp_path, mode):
    for name, body in (("curl", FAKE_CURL), ("python3", FAKE_CLASSIFIER)):
        tool = tmp_path / name
        tool.write_text(f"#!{sys.executable}\n{body}")
        tool.chmod(0o700)
    trace = tmp_path / "requests"
    result = subprocess.run(
        ["bash", str(SCRIPT), "go"], capture_output=True, text=True, timeout=10, check=False,
        env={
            **os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "COOLIFY_TEST_MODE": mode, "COOLIFY_TEST_TRACE": str(trace),
            "COOLIFY_STAGING_TOKEN": "fake-token", "GH_TOKEN": "fake-github-token",
            "GITHUB_SHA": "a" * 40, "STAGING_PAIR_DJANGO_REVISION": "a" * 40,
            "STAGING_PAIR_DJANGO_DEPLOYMENT": "mock-django",
        },
    )
    assert result.returncode != 0
    assert "could not be reverified" in result.stdout
    assert all(line.startswith("GET ") for line in trace.read_text().splitlines())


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
    assert steps[deploy]["id"] == "django"
    assert steps[go_deploy]["if"] == (
        "steps.verify.outputs.deploy == 'true' && env.STAGING_DJANGO_AUTO_DEPLOY == 'true'"
        " && env.STAGING_GO_AUTO_DEPLOY == 'true' && steps.django.outputs.revision == github.sha"
        " && steps.django.outputs.deployment != ''"
    )
    assert steps[go_deploy]["env"]["STAGING_PAIR_DJANGO_REVISION"] == (
        "${{ steps.django.outputs.revision }}"
    )
    assert steps[go_deploy]["env"]["STAGING_PAIR_DJANGO_DEPLOYMENT"] == (
        "${{ steps.django.outputs.deployment }}"
    )
    assert job["concurrency"] == {"group": "coolify-staging", "cancel-in-progress": False,
                                  "queue": "max"}
    workflow_path = SCRIPT.parents[2] / ".github/workflows/backend-dev-ci.yml"
    workflow = yaml.safe_load(workflow_path.read_text())
    assert "github.run_id" in workflow["concurrency"]["group"]
    assert workflow["concurrency"]["cancel-in-progress"] == (
        "${{ github.ref != 'refs/heads/backend-dev' }}"
    )
    assert not steps[go_deploy].get("continue-on-error")


@pytest.mark.parametrize("suffix", ["", ".registry"])
def test_go_api_provisions_private_studio_listener(suffix):
    manifest = SCRIPT.parents[2] / f"docker-compose.go-staging{suffix}.yml"
    api = yaml.safe_load(manifest.read_text())["services"]["go-api"]
    env = api["environment"]
    assert "HOOKSTRIDE_GO_PROJECT_ADMISSION" not in env
    assert not any(key.startswith("HOOKSTRIDE_GO_STUDIO_") for key in env)
    assert "HOOKSTRIDE_GO_FLEET_TARGET_ID" in env["HOOKSTRIDE_GO_FLEET_TARGET_ID"]
    assert "hookstride-go-dashboard" in api["networks"]["dashboard"]["aliases"]
    assert "8092" not in str(api.get("ports", [])) + str(api.get("labels", {}))
