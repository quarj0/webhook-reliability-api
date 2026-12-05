import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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
