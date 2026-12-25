import { notFound } from "next/navigation";
import Link from "next/link";
import { publicMetadata } from "@/lib/public-metadata";
import { comparisons, comparisonRows } from "@/lib/acquisition";
import { CompetitorComparisonPage } from "@/components/competitor-comparison";
import { competitorComparisons } from "@/lib/competitor-comparisons";
import { AcquisitionPage, AcquisitionFaq } from "@/components/acquisition-page";
type Props = { params: Promise<{ slug: string }> };
export function generateStaticParams() {
  return [
    ...new Set(
      [...comparisons, ...competitorComparisons].map(({ slug }) => slug),
    ),
  ].map((slug) => ({ slug }));
}
export async function generateMetadata({ params }: Props) {
  const { slug } = await params;
  const item =
    competitorComparisons.find((x) => x.slug === slug) ??
    comparisons.find((x) => x.slug === slug);
  if (!item) notFound();
  return publicMetadata(item.title, item.description, "/compare/" + slug);
}
export default async function Page({ params }: Props) {
  const { slug } = await params;
  const competitor = competitorComparisons.find((x) => x.slug === slug);
  if (competitor) return <CompetitorComparisonPage comparison={competitor} />;
  const item = comparisons.find((x) => x.slug === slug);
  if (!item) notFound();
  return (
    <AcquisitionPage
      title={item.title}
      description={item.intro}
      eyebrow="WEBHOOK INFRASTRUCTURE COMPARISON"
    >
      <section className="acq-section">
        <h2>Compare capabilities</h2>
        <p>
          Event units, messages and events are not interchangeable. Retention,
          plan limits and retry eligibility differ between services.
        </p>
        <div
          className="acq-table-wrap"
          tabIndex={0}
          role="region"
          aria-label={"Hookstride and " + item.name + " comparison"}
        >
          <table className="acq-table">
            <thead>
              <tr>
                <th scope="col">Capability</th>
                <th scope="col">Hookstride</th>
                <th scope="col">{item.name}</th>
              </tr>
            </thead>
            <tbody>
              {comparisonRows.map(([label, value], i) => (
                <tr key={label}>
                  <th scope="row">{label}</th>
                  <td>{value}</td>
                  <td>{item.rows[i]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          See{" "}
          <Link href="/#pricing">Hookstride&apos;s live pricing catalog</Link>{" "}
          for the current Free, Flex and Team allowances and prices. Check the
          competitor&apos;s own pricing for current terms.
        </p>
      </section>
      <section className="acq-section">
        <h2>Choose the right approach</h2>
        <h3>When Hookstride fits</h3>
        <p>{item.choose}</p>
        <h3>When {item.name} fits</h3>
        <p>{item.alternative}</p>
      </section>
      {item.sources.length > 0 && (
        <section className="acq-section">
          <h2>Sources and pricing verification</h2>
          <p>
            Public documentation checked 7 December 2026. Offer details can
            change.
          </p>
          <ul className="acq-links">
            {item.sources.map((source) => (
              <li key={source.url}>
                <a href={source.url}>{source.label}</a>
              </li>
            ))}
          </ul>
        </section>
      )}
      <AcquisitionFaq
        questions={[
          {
            question:
              "Does managed webhook delivery guarantee exactly-once processing?",
            answer:
              "No. A receiver may process a request before its response is lost. Retry and replay can repeat business effects; design receivers to be idempotent.",
          },
          {
            question: "How should I compare the cost?",
            answer:
              "Compare accepted and delivered event definitions, payload size, retention, throughput and engineering operations. Hookstride publishes its current prepaid offers in the pricing section.",
          },
        ]}
      />
    </AcquisitionPage>
  );
}
