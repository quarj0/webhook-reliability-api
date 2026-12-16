import type { ReactNode } from "react";

export type DashboardDlqRow = {
  id: string;
  state: ReactNode;
  event: ReactNode;
  destination: ReactNode;
  failure: ReactNode;
  recovery: ReactNode;
  onInspect?: () => void;
};

export function DashboardDlqTable({ rows, empty }: { rows: DashboardDlqRow[]; empty: string }) {
  return <section className="hs-dlq-table" aria-label="Dead Letter Queue deliveries">
    <table>
      <thead><tr><th scope="col">State</th><th scope="col">Event ID &amp; Type</th>
        <th scope="col">Destination</th><th scope="col">Failure Reason</th><th scope="col">Recovery</th></tr></thead>
      <tbody>{rows.length ? rows.map(row => <tr key={row.id} onClick={row.onInspect} data-inspect={!!row.onInspect || undefined}>
        <td>{row.state}</td><td>{row.event}</td><td>{row.destination}</td><td>{row.failure}</td><td>{row.recovery}</td>
      </tr>) : <tr><td colSpan={5}>{empty}</td></tr>}</tbody>
    </table>
  </section>;
}
