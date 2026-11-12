export const INTERVAL_MS = 300_000;
export const SERVICES = ["frontend", "api", "readiness", "delivery"];
const DAY_MS = 86_400_000;
const DAY_SLOTS = DAY_MS / INTERVAL_MS;

export class MonitorStore {
  constructor(sql) {
    this.sql = sql;
    sql.exec(`CREATE TABLE IF NOT EXISTS checks (
      service TEXT NOT NULL, slot INTEGER NOT NULL, measured_at INTEGER NOT NULL,
      result TEXT NOT NULL CHECK(result IN ('up', 'down', 'unknown')),
      reason TEXT NOT NULL, region TEXT NOT NULL, PRIMARY KEY(service, slot)
    )`);
    sql.exec(`CREATE TABLE IF NOT EXISTS incident_events (
      id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL,
      service TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('opened', 'resolved')),
      recorded_at INTEGER NOT NULL
    )`);
    sql.exec("CREATE INDEX IF NOT EXISTS incident_service ON incident_events(service, id DESC)");
    sql.exec("CREATE INDEX IF NOT EXISTS incident_identity ON incident_events(incident_id, action)");
    sql.exec("CREATE INDEX IF NOT EXISTS incident_resolved ON incident_events(action, recorded_at, incident_id)");
    sql.exec("CREATE INDEX IF NOT EXISTS checks_slot ON checks(slot)");
    sql.exec("CREATE INDEX IF NOT EXISTS checks_measured ON checks(measured_at DESC)");
    sql.exec(`CREATE TABLE IF NOT EXISTS daily_counts (
      service TEXT NOT NULL, day INTEGER NOT NULL, result TEXT NOT NULL,
      n INTEGER NOT NULL, PRIMARY KEY(service, day, result)
    )`);
    sql.exec("CREATE INDEX IF NOT EXISTS daily_day ON daily_counts(day)");
    sql.exec("CREATE TABLE IF NOT EXISTS monitor_meta (name TEXT PRIMARY KEY)");
    if (!this.rows("SELECT name FROM monitor_meta WHERE name='daily_counts_v1'").length) {
      // Preserve existing observations; rerunning after an interrupted upgrade
      // replaces counts rather than double-counting them.
      sql.exec(`INSERT INTO daily_counts(service, day, result, n)
        SELECT service, CAST(slot / ${DAY_SLOTS} AS INTEGER), result, COUNT(*)
        FROM checks GROUP BY service, CAST(slot / ${DAY_SLOTS} AS INTEGER), result
        ON CONFLICT(service, day, result) DO UPDATE SET n=excluded.n`);
      sql.exec("INSERT INTO monitor_meta(name) VALUES ('daily_counts_v1')");
    }
  }

  rows(query, ...args) { return this.sql.exec(query, ...args).toArray(); }

  hasSlot(slot) {
    return this.rows("SELECT COUNT(*) AS n FROM checks WHERE slot=?", slot)[0].n === 4;
  }

  record(service, result, reason, now, region) {
    if (!SERVICES.includes(service) || !["up", "down", "unknown"].includes(result)) {
      throw new Error("Invalid monitor observation");
    }
    const slot = Math.floor(now / INTERVAL_MS);
    const added = this.rows(`INSERT OR IGNORE INTO checks
      (service, slot, measured_at, result, reason, region) VALUES (?, ?, ?, ?, ?, ?)
      RETURNING service`, service, slot, now, result, reason, region);
    if (!added.length) return;
    this.sql.exec(`INSERT INTO daily_counts(service, day, result, n) VALUES (?, ?, ?, 1)
      ON CONFLICT(service, day, result) DO UPDATE SET n=n+1`,
    service, Math.floor(slot / DAY_SLOTS), result);
    if (result === "unknown") return;
    const previous = this.rows("SELECT result FROM checks WHERE service=? AND slot=?", service, slot - 1)[0];
    if (previous?.result !== result) return;
    const latest = this.rows("SELECT * FROM incident_events WHERE service=? ORDER BY id DESC LIMIT 1", service)[0];
    if (result === "down" && latest?.action !== "opened") {
      this.sql.exec("INSERT INTO incident_events (incident_id, service, action, recorded_at) VALUES (?, ?, 'opened', ?)",
        crypto.randomUUID(), service, now);
    } else if (result === "up" && latest?.action === "opened") {
      this.sql.exec("INSERT INTO incident_events (incident_id, service, action, recorded_at) VALUES (?, ?, 'resolved', ?)",
        latest.incident_id, service, now);
    }
  }

  latest(now) {
    return this.rows(`SELECT measured_at, region FROM checks WHERE measured_at<=?
      ORDER BY measured_at DESC LIMIT 1`, now)[0] ?? null;
  }

  counts(service, start, end) {
    const firstDay = Math.ceil(start / DAY_SLOTS);
    const lastDay = Math.floor((end + 1) / DAY_SLOTS) - 1;
    const totals = { up: 0, down: 0 };
    const add = rows => rows.forEach(row => {
      if (row.result in totals) totals[row.result] += row.n;
    });
    add(this.rows(`SELECT result, SUM(n) AS n FROM daily_counts
      WHERE service=? AND day BETWEEN ? AND ? GROUP BY result`, service, firstDay, lastDay));
    // Only the two partial boundary days use raw observations. Whole days use
    // tiny aggregates, so a 30-day report never scans 30 days of samples.
    for (const [left, right] of [[start, firstDay * DAY_SLOTS - 1], [(lastDay + 1) * DAY_SLOTS, end]]) {
      if (left > right) continue;
      add(this.rows(`SELECT result, COUNT(*) AS n FROM checks
        WHERE service=? AND slot BETWEEN ? AND ? GROUP BY result`, service, left, right));
    }
    return totals;
  }

  report(now, days = 30) {
    if (![1, 7, 30].includes(days)) throw new Error("Invalid reporting window");
    const end = Math.floor(now / INTERVAL_MS);
    const expected = days * DAY_MS / INTERVAL_MS;
    const start = end - expected + 1;
    const services = {};
    for (const service of SERVICES) {
      const { up, down } = this.counts(service, start, end);
      const observed = up + down;
      const latest = this.rows(`SELECT slot, result FROM checks
        WHERE service=? AND slot<=? ORDER BY slot DESC LIMIT 1`, service, end)[0];
      services[service] = {
        current: latest && end - latest.slot <= 1 ? latest.result : "unknown",
        expected, observed, missing_or_unknown: expected - observed,
        coverage_percent: Math.round(10000 * observed / expected) / 100,
        availability_percent: observed && observed / expected >= 0.95
          ? Math.round(10000 * up / observed) / 100 : null,
      };
    }
    const incidents = this.rows(`SELECT o.incident_id, o.service, o.recorded_at AS opened,
      r.recorded_at AS resolved FROM incident_events o LEFT JOIN incident_events r
      ON r.incident_id=o.incident_id AND r.action='resolved' AND r.recorded_at<=?
      WHERE o.action='opened' AND o.recorded_at<=?
      ORDER BY r.recorded_at IS NULL DESC, o.id DESC LIMIT 40`, now, now)
      .map(row => ({ id: row.incident_id, service: row.service,
        opened_at: new Date(row.opened).toISOString(),
        resolved_at: row.resolved === null ? null : new Date(row.resolved).toISOString() }));
    const latest = this.latest(now);
    return {
      schema_version: 1, generated_at: new Date(now).toISOString(),
      probe_type: "external", window_days: days, interval_seconds: INTERVAL_MS / 1000,
      last_observation_at: latest === null ? null : new Date(latest.measured_at).toISOString(),
      scheduler_lag_seconds: latest === null ? null : Math.max(0, Math.floor((now - latest.measured_at) / 1000)),
      probe_region: latest?.region ?? null, services, incidents,
      caveat: "External health observations, not signed delivery receipts or an SLA. Missing samples are unknown. Region is a placement hint, not verified geographic provenance.",
    };
  }

  prune(now) {
    this.sql.exec("DELETE FROM checks WHERE slot < ?", Math.floor((now - 90 * DAY_MS) / INTERVAL_MS));
    this.sql.exec("DELETE FROM daily_counts WHERE day < ?", Math.floor((now - 90 * DAY_MS) / DAY_MS));
    this.sql.exec(`DELETE FROM incident_events WHERE incident_id IN (
      SELECT incident_id FROM incident_events WHERE action='resolved' AND recorded_at < ?
    )`, now - 365 * DAY_MS);
  }
}
