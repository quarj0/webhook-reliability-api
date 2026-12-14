"""Read-only PostgreSQL round-trip baseline; never print connection details."""

import argparse
import json
import math
import time

from scripts.ops.database_migration_check import database


def summarize(samples):
    values = sorted(samples)
    return {
        label: round(values[max(0, math.ceil(len(values) * fraction) - 1)], 3)
        for label, fraction in (("p50_ms", 0.5), ("p95_ms", 0.95), ("p99_ms", 0.99))
    }


def measure(variable, samples):
    begin = time.perf_counter()
    with database(variable) as connection:
        connect_ms = (time.perf_counter() - begin) * 1000
        for _ in range(5):
            connection.execute("SELECT 1").fetchone()
        latencies = []
        for _ in range(samples):
            begin = time.perf_counter()
            if connection.execute("SELECT 1").fetchone() != (1,):
                raise RuntimeError("Unexpected query result.")
            latencies.append((time.perf_counter() - begin) * 1000)
        return {
            "postgres_major": connection.info.server_version // 10000,
            "connection_setup_ms": round(connect_ms, 3),
            "samples": samples,
            **summarize(latencies),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--source-only", action="store_true")
    args = parser.parse_args()
    if not 10 <= args.samples <= 1000:
        parser.error("samples must be between 10 and 1000")
    try:
        report = {"source": measure("HOOKSTRIDE_SOURCE_DATABASE_URL", args.samples)}
        if not args.source_only:
            report["target"] = measure("HOOKSTRIDE_TARGET_DATABASE_URL", args.samples)
        print(json.dumps(report, sort_keys=True))
    except Exception as exc:
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
