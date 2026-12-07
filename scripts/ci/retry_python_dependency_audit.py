"""Retry interrupted pip-audit commands without overriding advisory results."""
import argparse
import subprocess
import time
from pathlib import Path

DELAYS = (5, 10)


def run_audit(reports, name, *, run=subprocess.run, sleep=time.sleep):
    report = reports / f"{name}.json"
    requirements = reports / f"{name}-requirements.txt"
    command = (
        "uvx", "--python", "3.14.6", "pip-audit",
        "--no-deps", "--disable-pip", "--strict", "--format", "json",
        "-r", str(requirements), "-o", str(report),
    )
    for delay in (*DELAYS, None):
        # Never interpret leftover output from an earlier invocation.
        report.unlink(missing_ok=True)
        code = run(command, check=False).returncode
        if code == 0 or (report.exists() and report.stat().st_size) or delay is None:
            return code
        print(f"::warning::Python advisory query for {name} produced no report; retrying.")
        sleep(delay)
    raise AssertionError("Audit retry loop did not report a result")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path)
    parser.add_argument("name", choices=("backend", "cli"))
    args = parser.parse_args()
    raise SystemExit(run_audit(args.reports, args.name))


if __name__ == "__main__":
    main()
