import type { DeliveryTrend } from "@/lib/delivery-metrics";

import styles from "./delivery-trend.module.css";

const series = [
  { key: "total", label: "Accepted", line: styles.accepted },
  { key: "delivered", label: "Delivered", line: styles.delivered },
  { key: "failed", label: "Failed", line: styles.failed },
] as const;

const number = new Intl.NumberFormat();
const axisNumber = new Intl.NumberFormat(undefined, { notation: "compact" });
const day = new Intl.DateTimeFormat("en", {
  timeZone: "UTC", month: "short", day: "numeric",
});
const hour = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

export function DeliveryTrendChart({ trend, variant = "line" }: { trend?: DeliveryTrend; variant?: "line" | "stacked" }) {
  if (!trend) {
    return <p className="workspace-muted" role="status">Delivery trend is unavailable.</p>;
  }

  const { buckets, interval } = trend;
  // Deliberately plot accepted event records rather than delivery attempts.
  const stacked = variant === "stacked";
  const peak = Math.max(0, ...buckets.flatMap((bucket) => stacked ? [bucket.delivered + bucket.pending + bucket.failed] : series.map(({ key }) => bucket[key])));
  const magnitude = Math.max(1, 10 ** Math.floor(Math.log10(Math.max(1, peak / 4))));
  const step = ([1, 2, 5, 10].find((n) => n * magnitude * 4 >= peak) ?? 10) * magnitude;
  const max = step * 4;
  const width = 600;
  const height = 180;
  const barStep = width / Math.max(1, buckets.length);
  const outcomes = ["delivered", "pending", "failed"] as const;
  const tickIndexes = [...new Set([0, Math.floor((buckets.length - 1) / 2), buckets.length - 1])];
  const format = (start: string, full = false) => {
    const date = new Date(start);
    if (interval === "day") return day.format(date);
    return full ? day.format(date) + ", " + hour.format(date) : hour.format(date);
  };

  return (
    <div className={styles.trend}>
      <p id="delivery-trend-description" className="workspace-muted">
        Events grouped by when they were accepted ({interval === "hour" ? "hourly" : "daily"} UTC).
        Delivered and Failed reflect their current outcome.
      </p>
      {peak === 0 ? (
        <p role="status" className="workspace-muted">No events were accepted in this window.</p>
      ) : (
        <figure className={styles.figure} aria-describedby="delivery-trend-description">
          <div className={styles.plot}>
            <div className={styles.scale} aria-hidden="true">
              {[4, 3, 2, 1, 0].map((i) => <span key={i}>{axisNumber.format(i * step)}</span>)}
            </div>
            <svg
              className={styles.surface}
              viewBox={`0 0 ${width} ${height}`}
              preserveAspectRatio="none"
              role="img"
              aria-label={stacked ? "Delivered, pending and failed events by acceptance time" : "Accepted, delivered and failed events over time"}
            >
              {[0, 1, 2, 3, 4].map((i) => (
                <line key={i} x1="0" x2={width} y1={height * i / 4} y2={height * i / 4}
                  className={styles.grid} vectorEffect="non-scaling-stroke" />
              ))}
              {stacked ? buckets.map((bucket, index) => {
                let bottom = 0;
                return <g key={bucket.start}>
                  {outcomes.map((key) => {
                    const h = height * bucket[key] / max;
                    const y = height - bottom - h;
                    bottom += h;
                    return h > 0 ? <rect key={key} x={barStep * (index + .15)} y={y}
                      width={barStep * .7} height={h} className={styles["bar_" + key]}>
                      <title>{format(bucket.start, true) + " · " + key + ": " + number.format(bucket[key])}</title>
                    </rect> : null;
                  })}
                </g>;
              }) : series.map(({ key, line }) => (
                <polyline
                  key={key}
                  fill="none"
                  vectorEffect="non-scaling-stroke"
                  className={`${styles.line} ${line}`}
                  points={buckets.map((bucket, i) => {
                    const x = width * i / Math.max(1, buckets.length - 1);
                    const y = height * (1 - bucket[key] / max);
                    return `${x},${y}`;
                  }).join(" ")}
                />
              ))}
            </svg>
            <div className={styles.timeScale} aria-hidden="true">
              {tickIndexes.map((i) => <span key={i}>{format(buckets[i].start, i === 0 || i === buckets.length - 1)}</span>)}
            </div>
          </div>
          <figcaption className={styles.legend}>
            {stacked ? outcomes.map(key => (
              <span key={key}><i aria-hidden="true" className={styles["bar_" + key]} />{key[0].toUpperCase() + key.slice(1)}</span>
            )) : series.map(({ key, label, line }) => (
              <span key={key}><i aria-hidden="true" className={line} />{label}</span>
            ))}
          </figcaption>
        </figure>
      )}
      <details className={styles.details}>
        <summary>View trend as a table</summary>
        <div className={styles.tableWrap}>
          <table>
            <caption className={styles.visuallyHidden}>Event counts by acceptance time (UTC)</caption>
            <thead>
              <tr>
                <th scope="col">{interval === "hour" ? "Hour (UTC)" : "Date (UTC)"}</th>
                {series.map(({ key, label }) => <th key={key} scope="col">{label}</th>)}
                {stacked && <th scope="col">Pending</th>}
              </tr>
            </thead>
            <tbody>
              {buckets.map((bucket) => (
                <tr key={bucket.start}>
                  <th scope="row"><time dateTime={bucket.start}>{format(bucket.start, true)}</time></th>
                  {series.map(({ key }) => <td key={key}>{number.format(bucket[key])}</td>)}
                  {stacked && <td>{number.format(bucket.pending)}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
