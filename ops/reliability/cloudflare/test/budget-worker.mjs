// Local-only runtime fixture. Never referenced by a deployment configuration.
import worker, { ReliabilityMonitor } from "../worker.mjs";
import { MonitorStore, INTERVAL_MS, SERVICES } from "../store.mjs";

export class BudgetMonitor extends ReliabilityMonitor {
  async fetch() {
    const now = Date.now();
    const end = Math.floor(now / INTERVAL_MS);
    const sql = this.ctx.storage.sql;
    for (const service of SERVICES) {
      sql.exec(`WITH RECURSIVE slots(n) AS (
        SELECT ? UNION ALL SELECT n+1 FROM slots WHERE n < ?
      ) INSERT OR IGNORE INTO checks(service, slot, measured_at, result, reason, region)
        SELECT ?, n, n*?, CASE WHEN n%11=0 THEN 'unknown' WHEN n%7=0 THEN 'down' ELSE 'up' END,
        'test', 'test-region' FROM slots`, end - 90 * 288, end, service, INTERVAL_MS);
    }
    sql.exec("DELETE FROM monitor_meta WHERE name='daily_counts_v1'");
    this.store = new MonitorStore(sql);
    let rowsRead = 0;
    this.store.sql = { exec(...args) {
      const cursor = sql.exec(...args);
      const rows = cursor.toArray();
      rowsRead += cursor.rowsRead;
      return { toArray: () => rows };
    } };
    for (const days of [1, 7, 30]) {
      await super.fetch(new Request(`https://internal/report?days=${days}`));
    }
    const reports = rowsRead;
    for (let n = 0; n < 100; n++) {
      await super.fetch(new Request("https://internal/report?days=30"));
    }
    const repeatedReports = rowsRead - reports;
    for (let n = 0; n < 100; n++) {
      await super.fetch(new Request("https://internal/fresh"));
    }
    return Response.json({ reports, repeatedReports, freshness: rowsRead - reports - repeatedReports });
  }
}

export default {
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (path === "/budget") return env.BUDGET.get(env.BUDGET.idFromName("test")).fetch(request);
    return worker.fetch(new Request("https://test/fresh", request), {
      MONITOR: { idFromName: () => "test", get: () => ({ fetch() { throw new Error("Quota exhausted"); } }) },
    });
  },
};
