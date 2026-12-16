import type { ReactNode } from "react";

type Payment = {
  id: string;
  date: string;
  reference: string;
  description: string;
  amount: string;
  status: ReactNode;
};

export function DashboardBillingHistory({ description, rows, empty, note, hidden, simulated }: {
  description: ReactNode;
  rows: Payment[];
  empty: string;
  note?: ReactNode;
  hidden?: boolean;
  simulated?: boolean;
}) {
  const headers = ["Date", "Reference", "Description", "Amount", "Status"];
  return <section hidden={hidden} className="workspace-card" aria-label={simulated ? "Simulated payment history" : undefined} aria-labelledby={simulated ? undefined : "history-heading"}>
    <div className="workspace-card-head">
      <div>
        <h2 id="history-heading">Payment history</h2>
        <p>{description}</p>
        {note && <p>{note}</p>}
      </div>
    </div>
    {rows.length ? <div className="workspace-scroll billing-history-scroll">
      <table className="workspace-table billing-history-table">
        <thead><tr>{headers.map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{rows.map(row => <tr key={row.id}>
          <td data-label="Date">{row.date}</td>
          <td data-label="Reference"><code>{row.reference}</code></td>
          <td data-label="Description">{row.description}</td>
          <td data-label="Amount">{row.amount}</td>
          <td data-label="Status">{row.status}</td>
        </tr>)}</tbody>
      </table>
    </div> : <div className="workspace-empty">{empty}</div>}
  </section>;
}
