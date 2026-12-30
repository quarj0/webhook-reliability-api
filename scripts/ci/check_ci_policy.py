"""Check the repository's canonical workflow layout without additional packages.

This is deliberately a narrow regression check, not a full YAML parser or a
substitute for actionlint, protected branches, and independent review.
"""

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def section(text, key):
    m = re.search(r"(?m)^" + re.escape(key) + r":\s*\n", text)
    if not m:
        raise ValueError(f"Missing canonical {key} section")
    tail = text[m.end() :]
    return re.split(r"(?m)^[A-Za-z_][\w-]*:", tail, maxsplit=1)[0]


def job(text, name):
    m = re.search(r"(?m)^  " + re.escape(name) + r":\s*\n", section(text, "jobs"))
    if not m:
        raise ValueError(f"Missing CI job {name}")
    return re.split(r"(?m)^  [A-Za-z_][\w-]*:", section(text, "jobs")[m.end() :], maxsplit=1)[0]


def events(text):
    return set(re.findall(r"(?m)^  ([A-Za-z_][\w-]*):", section(text, "on")))


def validate(workflows, config):
    errors = []
    ci = workflows["ci.yml"]
    if events(ci) != {"push", "workflow_dispatch"}:
        errors.append("Primary CI must be push/manual only")
    c = section(ci, "concurrency")
    if "${{ github.ref }}" not in c or "github.sha" in c or "cancel-in-progress: true" not in c:
        errors.append("Primary CI must cancel outdated runs per ref, not per SHA")
    if "python3 scripts/ci/check_ci_policy.py" not in job(ci, "test"):
        errors.append("CI policy guard is not invoked")
    reusable = {
        "frontend-ci.yml": ("frontend", "frontend_required"),
        "integration-ci.yml": ("cross-stack", "integration_required"),
    }
    for key, (_, file) in config["packages"].items():
        reusable[file] = ("validate-" + key.replace("_", "-"), key + "_required")
    expected = {
        file
        for file in workflows
        if re.fullmatch(
            r"hookstride-(?:cli-ci|(?:cpp|go|java|node|php|python|ruby|rust)-sdk-ci)\.yml", file
        )
        or file == "go-reliability-ci.yml"
    }
    if expected != {file for _, file in config["packages"].values()}:
        errors.append("Package registry does not match validation workflows")
    groups = set()
    for file, (name, output) in reusable.items():
        if file not in workflows:
            errors.append("Missing " + file)
            continue
        if events(workflows[file]) != {"workflow_call", "workflow_dispatch"}:
            errors.append(file + " must not trigger independent push/PR runs")
        c = section(workflows[file], "concurrency")
        if "${{ github.ref }}" not in c or "github.sha" in c or "cancel-in-progress: true" not in c:
            errors.append(file + " must cancel outdated validation per ref")
        # github.workflow resolves to the caller in reusable workflows.
        group = re.search(r"(?m)^  group: (.+)$", c)
        if not group or "github.workflow" in group[1] or group[1] in groups:
            errors.append(file + " must use a unique, explicit concurrency group")
        if group:
            groups.add(group[1])
        routed = job(ci, name)
        if (
            "needs: test" not in routed
            or f"needs.test.outputs.{output} == 'true'" not in routed
            or f"uses: ./.github/workflows/{file}" not in routed
        ):
            errors.append(file + " lost its scope-aware CI route")
        if not re.search(r"(?m)^      " + re.escape(output) + r": ", job(ci, "test")):
            errors.append(file + " lost its primary job output")
    monitor = section(workflows["reliability-monitor-ci.yml"], "on")
    if ".github/workflows/ci.yml" in monitor:
        errors.append("Monitor must not run on unrelated primary CI edits")
    if "npm audit --audit-level=high" not in workflows["reliability-monitor-ci.yml"]:
        errors.append("Monitor dependency audit is missing")
    if config["production"] or os.environ.get("GITHUB_REF") == "refs/heads/main":
        docker = job(ci, "docker")
        if (
            not re.search(r"(?m)^    runs-on: ubuntu-24[.]04$", docker)
            or 'run: test "$RUNNER_ENVIRONMENT" = github-hosted' not in docker
            or not re.search(r"(?m)^      github.event_name == 'push' &&$", docker)
            or not re.search(r"(?m)^      github.ref == 'refs/heads/main'$", docker)
            or "packages: write" not in docker
            or (
                "HOOKSTRIDE_PROD_IMAGE_TOKEN: ${{ github.ref == 'refs/heads/main'"
                " && github.token || '' }}"
            ) not in docker
        ):
            errors.append("Production publication must use the hosted main-push lane")
        rehearsal = job(ci, "docker-branch-rehearsal")
        if "packages: write" in rehearsal or "HOOKSTRIDE_PROD_IMAGE_TOKEN" in rehearsal:
            errors.append("Branch rehearsal must not receive publication permissions")
        if "Require successful release validation before building" not in docker or any(
            marker not in docker
            for marker in (
                "needs.test.outputs.backend_required",
                "needs.frontend.result",
                "needs.cross-stack.result",
                "needs.dependency-audit.result",
                "Required production validation was skipped or unsuccessful",
            )
        ):
            errors.append("Production fail-closed gate missing")
        if "uses: ./.github/workflows/billing-settlement-ci.yml" not in job(ci, "intake-postgres"):
            errors.append("PostgreSQL release workflow is missing")
        for name in ("docker", "docker-branch-rehearsal"):
            gate = job(ci, name)
            if (
                not re.search(r"(?m)^    needs: .*\bintake-postgres\b", gate)
                or "INTAKE_RESULT: ${{ needs.intake-postgres.result }}" not in gate
                or '"$INTAKE_RESULT" != success' not in gate
            ):
                errors.append(f"{name} must require successful PostgreSQL validation")
        audit_events = section(workflows["dependency-security-audit.yml"], "on")
        branches = re.search(r"(?m)^    branches: (.+)$", audit_events)
        if "push" in events(workflows["dependency-security-audit.yml"]) and (
            not branches
            or any(
                x.strip().strip("'\"") in ("main", "*", "**")
                for x in branches[1].strip("[]").split(",")
            )
        ):
            errors.append("Production dependency audit is triggered twice")
        if "uses: ./.github/workflows/dependency-security-audit.yml" not in job(
            ci, "dependency-audit"
        ):
            errors.append("Production dependency audit is not called")
    audit = workflows["dependency-security-audit.yml"]
    if "pull_request" in events(audit):
        for name in ("audit-frontend", "audit-python"):
            lane = job(audit, name)
            if (
                not re.search(r"(?m)^    runs-on: ubuntu-24\.04\s*$", lane)
                or "github.event_name == 'pull_request'" not in lane
                or 'run: test "$RUNNER_ENVIRONMENT" = github-hosted' not in lane
            ):
                errors.append(f"{name} must isolate PR audits on disposable hosted runners")
        if not re.search(r"(?m)^permissions:\n  contents: read\s*$", audit):
            errors.append("PR dependency audits must use read-only contents permissions")
    if any(int(n) > 3 for n in re.findall(r"retention-days: (\d+)", audit)):
        errors.append("Diagnostic dependency audit artifacts exceed three days")
    return errors


def main():
    config = json.loads(Path(__file__).with_name("ci_policy.json").read_text())
    workflows = {p.name: p.read_text() for p in (ROOT / ".github/workflows").glob("*.yml")}
    errors = validate(workflows, config)
    if errors:
        raise SystemExit("\n".join(errors))
    print("CI policy passed: reusable triggers, cancellation, routes, and release safeguards.")


if __name__ == "__main__":
    main()

