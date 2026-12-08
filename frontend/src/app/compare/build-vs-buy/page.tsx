import { AcquisitionPage } from "@/components/acquisition-page";
import { comparisons, comparisonRows } from "@/lib/acquisition";
import { publicMetadata } from "@/lib/public-metadata";

const item = comparisons[0];
export const metadata = publicMetadata(item.title, item.description, "/compare/build-vs-buy");

export default function Page() {
  return (
    <AcquisitionPage title={item.title} description={item.intro} eyebrow="WEBHOOK INFRASTRUCTURE">
      <section className="acq-section">
        <h2>Compare capabilities</h2>
        <div className="acq-table-wrap" tabIndex={0} role="region" aria-label="Webhook infrastructure comparison">
          <table className="acq-table">
            <thead><tr><th scope="col">Capability</th><th scope="col">Hookstride</th><th scope="col">Build it yourself</th></tr></thead>
            <tbody>{comparisonRows.map(([label, value], index) => (
              <tr key={label}><th scope="row">{label}</th><td>{value}</td><td>{item.rows[index]}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </section>
      <section className="acq-section">
        <h2>What to weigh</h2>
        <p>{item.choose}</p>
        <p>{item.alternative}</p>
        <a href="/#pricing">See current Hookstride plans →</a>
      </section>
    </AcquisitionPage>
  );
}
