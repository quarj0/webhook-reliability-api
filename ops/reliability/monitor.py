#!/usr/bin/env python3
"""Independent Hookstride checks and append-only operational history.

Run this OUTSIDE Hookstride's backend VPS. No credentials are needed for public
checks. Synthetic delivery is handled by synthetic.py using an isolated test
project, never customer data.
"""

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DEFAULT_INTERVAL = 300
SERVICE_NAMES = ("frontend", "api", "readiness", "delivery")
CHECK_PATHS = {
    "frontend": ("/", None),
    "api": ("/health/", "ok"),
    "readiness": ("/ready/", "ready"),
    "delivery": ("/status/", "operational"),
}


def utc(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def secure_origin(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https" or not parsed.hostname
        or parsed.username or parsed.password or parsed.query or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        raise ValueError("Monitor origins must be HTTPS origins without paths or credentials.")
    return value.rstrip("/")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check_https(url, expected, *, timeout=8, opener=None):
    """Return only bounded non-sensitive check state; never store response bodies."""
    opener = opener or build_opener(NoRedirect())
    request = Request(url, headers={"User-Agent": "Hookstride-Independent-Monitor/1"})
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.status != 200:
                return "down", "http_status"
            if expected:
                try:
                    payload = json.loads(response.read(2048))
                except (ValueError, UnicodeDecodeError):
                    return "down", "unexpected_response"
                if not isinstance(payload, dict) or payload.get("status") != expected:
                    return "down", "unexpected_response"
            return "up", "ok"
    except HTTPError:
        return "down", "http_status"
    except (URLError, TimeoutError, OSError):
        return "down", "connection_error"


def init_store(conn):
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        slot INTEGER NOT NULL,
        measured_at TEXT NOT NULL,
        result TEXT NOT NULL CHECK (result IN ('up', 'down', 'unknown')),
        reason TEXT NOT NULL,
        region TEXT NOT NULL,
        UNIQUE(name, slot)
    );
    CREATE INDEX IF NOT EXISTS checks_recent ON checks(name, slot DESC);
    CREATE TABLE IF NOT EXISTS incident_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        incident_id TEXT NOT NULL,
        service TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('opened', 'resolved')),
        recorded_at TEXT NOT NULL,
        reason TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS incident_events_latest
        ON incident_events(service, id DESC);
    """)


def last_incident_state(conn, service):
    row = conn.execute(
        "SELECT incident_id, action FROM incident_events WHERE service=? "
        "ORDER BY id DESC LIMIT 1", (service,)
    ).fetchone()
    return row if row else (None, None)


def record_check(conn, service, slot, observed, result, reason, region):
    """A second scheduler cannot overwrite an existing observation for a slot."""
    if service not in SERVICE_NAMES or result not in ("up", "down", "unknown"):
        raise ValueError("Invalid service or result.")
    with conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO checks(name, slot, measured_at, result, reason, region) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (service, slot, utc(observed), result, reason, region),
        )
        if cur.rowcount != 1:
            return False
        last = conn.execute(
            "SELECT slot, result, reason FROM checks WHERE name=? "
            "ORDER BY slot DESC LIMIT 2", (service,)
        ).fetchall()
        if len(last) != 2 or last[0][0] != slot or last[1][0] != slot - 1:
            return True
        incident_id, action = last_incident_state(conn, service)
        # Require two adjacent, confirming samples. Unknowns never open/close.
        if last[0][1] == last[1][1] == "down" and action != "opened":
            conn.execute(
                "INSERT INTO incident_events(incident_id, service, action, recorded_at, reason) "
                "VALUES (?, ?, 'opened', ?, ?)",
                (str(uuid.uuid4()), service, utc(observed), last[0][2]),
            )
        if last[0][1] == last[1][1] == "up" and action == "opened":
            conn.execute(
                "INSERT INTO incident_events(incident_id, service, action, recorded_at, reason) "
                "VALUES (?, ?, 'resolved', ?, 'recovered')",
                (incident_id, service, utc(observed)),
            )
    return True


def run_checks(conn, frontend, api, region, *, now=None, interval=DEFAULT_INTERVAL):
    if not region or len(region) > 64:
        raise ValueError("A short region label is required.")
    now = now or datetime.now(UTC)
    if interval < 60 or interval > 3600:
        raise ValueError("Interval must be between 60 and 3600 seconds.")
    slot = int(now.timestamp()) // interval
    results = {}
    for service in SERVICE_NAMES:
        path, expected = CHECK_PATHS[service]
        origin = frontend if service == "frontend" else api
        result, reason = check_https(origin + path, expected)
        record_check(conn, service, slot, now, result, reason, region)
        results[service] = result
    return results


def summarize(conn, *, now=None, days=30, interval=DEFAULT_INTERVAL,
              min_coverage=0.95):
    now = now or datetime.now(UTC)
    if days not in (1, 7, 30):
        raise ValueError("Only the documented 1, 7 and 30 day windows are supported.")
    end = int(now.timestamp()) // interval
    start = end - (days * 86400 // interval) + 1
    expected = end - start + 1
    summary = {}
    for service in SERVICE_NAMES:
        rows = conn.execute(
            "SELECT slot, result FROM checks WHERE name=? AND slot BETWEEN ? AND ?",
            (service, start, end),
        ).fetchall()
        counts = {"up": 0, "down": 0, "unknown": 0}
        for _, result in rows:
            counts[result] += 1
        observed = counts["up"] + counts["down"]
        coverage = observed / expected
        current_slot = max((slot for slot, _ in rows), default=None)
        latest = next((result for slot, result in rows if slot == current_slot), None)
        current = latest if current_slot is not None and end - current_slot <= 1 else "unknown"
        summary[service] = {
            "current": current,
            "observed": observed,
            "missing_or_unknown": expected - observed,
            "expected": expected,
            "coverage_percent": round(100 * coverage, 2),
            "availability_percent": (
                round(100 * counts["up"] / observed, 2)
                if observed and coverage >= min_coverage else None
            ),
        }
    # Never let a long-running open incident fall out of a recent-history
    # window. Always include unresolved incidents before bounded closed ones.
    open_rows = conn.execute(
        "SELECT o.incident_id, o.service, o.recorded_at "
        "FROM incident_events AS o WHERE o.action='opened' "
        "AND NOT EXISTS (SELECT 1 FROM incident_events AS r "
        "WHERE r.incident_id=o.incident_id AND r.action='resolved') "
        "ORDER BY o.id DESC"
    ).fetchall()
    closed_rows = conn.execute(
        "SELECT r.incident_id, o.service, o.recorded_at, r.recorded_at "
        "FROM incident_events AS r "
        "JOIN incident_events AS o ON o.incident_id=r.incident_id "
        "AND o.action='opened' WHERE r.action='resolved' "
        "ORDER BY r.id DESC LIMIT 40"
    ).fetchall()
    history = [
        {
            "id": incident_id, "service": service,
            "opened_at": opened, "resolved_at": None,
        }
        for incident_id, service, opened in open_rows
    ]
    history.extend(
        {
            "id": incident_id, "service": service,
            "opened_at": opened, "resolved_at": resolved,
        }
        for incident_id, service, opened, resolved in closed_rows
    )
    return {
        "schema_version": 1,
        "generated_at": utc(now),
        "probe_type": "external",
        "window_days": days,
        "services": summary,
        "incidents": history,
        "caveat": "Observed checks only; missing data is not counted as uptime. "
                  "No SLA or historical uptime is claimed without sufficient coverage.",
    }


def prune_history(conn, *, now=None, check_days=90, incident_days=365,
                  interval=DEFAULT_INTERVAL):
    """Retention removes old records only; samples never change in-place."""
    now = now or datetime.now(UTC)
    if check_days < 30 or incident_days < check_days:
        raise ValueError("Check retention >=30 days; incident retention >= check retention.")
    cutoff_slot = int(now.timestamp()) // interval - (check_days * 86400 // interval)
    incident_cutoff = utc(now - timedelta(days=incident_days))
    with conn:
        samples = conn.execute(
            "DELETE FROM checks WHERE slot < ?", (cutoff_slot,)
        ).rowcount
        # Only purge fully resolved incidents whose resolution is older than
        # retention. Never discard an unresolved incident's open transition.
        finished = conn.execute(
            "SELECT incident_id FROM incident_events GROUP BY incident_id "
            "HAVING SUM(CASE WHEN action='resolved' THEN 1 ELSE 0 END) > 0 "
            "AND MAX(recorded_at) < ?", (incident_cutoff,)
        ).fetchall()
        for (incident_id,) in finished:
            conn.execute(
                "DELETE FROM incident_events WHERE incident_id=?", (incident_id,)
            )
    return {"expired_samples": samples, "expired_incidents": len(finished)}


def write_report(path, data):
    """Atomic replacement: no partially written public report."""
    destination = Path(path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".hookstride-report-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
        os.chmod(temp, 0o644)
        os.replace(temp, destination)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "report", "prune"))
    parser.add_argument("--db", required=True)
    parser.add_argument("--frontend-origin", default="https://hookstride.com")
    parser.add_argument("--api-origin", default="")
    parser.add_argument("--region", default="")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL)
    parser.add_argument("--days", type=int, choices=(1, 7, 30), default=30)
    parser.add_argument("--output")
    parser.add_argument("--retain-days", type=int, default=90)
    parser.add_argument("--incident-retain-days", type=int, default=365)
    args = parser.parse_args(argv)
    if args.interval < 60 or args.interval > 3600:
        parser.error("--interval must be between 60 and 3600")
    db = sqlite3.connect(args.db, timeout=10)
    try:
        init_store(db)
        if args.command == "check":
            if not args.api_origin or not args.region:
                parser.error("check requires --api-origin and --region")
            results = run_checks(
                db, secure_origin(args.frontend_origin),
                secure_origin(args.api_origin), args.region, interval=args.interval,
            )
            print(json.dumps(results, sort_keys=True))
            # A failing check must not prevent an external scheduler from
            # continuing to collect independent samples.
            return 0
        if args.command == "prune":
            print(json.dumps(prune_history(
                db, check_days=args.retain_days,
                incident_days=args.incident_retain_days, interval=args.interval,
            ), sort_keys=True))
            return 0
        if not args.output:
            parser.error("report requires --output")
        write_report(args.output, summarize(db, days=args.days, interval=args.interval))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
