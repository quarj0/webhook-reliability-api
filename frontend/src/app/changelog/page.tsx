import type { Metadata } from "next";
import Link from "next/link";
import { PublicShell } from "@/components/public-redesign-shell";
import { publicMetadata } from "@/lib/public-metadata";
import { changelogForOrigin, type ChangelogEntry } from "@/lib/changelog";
import "./changelog.css";

// The deployment origin is a runtime binding on the development Worker.
// Do not reuse a production prerender for the preview list.
export const dynamic = "force-dynamic";

export const metadata: Metadata = publicMetadata(
  "Changelog",
  "See what is new at Hookstride: product updates, developer improvements, fixes and release notes.",
  "/changelog",
);

const dateFormat = new Intl.DateTimeFormat("en-US", {
  year: "numeric", month: "long", day: "numeric", timeZone: "UTC",
});

function ReleaseTimeline({ entries }: { entries: readonly ChangelogEntry[] }) {
  return (
    <ol className="changelog-timeline" role="list">
      {entries.map(entry => (
        <li key={entry.id} className="changelog-row">
          <div className="changelog-date">
            <time dateTime={entry.date}>{dateFormat.format(new Date(entry.date + "T00:00:00Z"))}</time>
          </div>
          <article id={entry.id} className="changelog-entry" aria-labelledby={entry.id + "-title"}>
            <div className="changelog-entry-top">
              <span className="changelog-category">{entry.category}</span>
              <a className="changelog-permalink" href={"#" + entry.id} aria-label={"Permalink to " + entry.title}>
                <span aria-hidden="true">#</span>
              </a>
            </div>
            <h3 id={entry.id + "-title"}>{entry.title}</h3>
            <p className="changelog-summary">{entry.summary}</p>
            <ul className="changelog-highlights">
              {entry.highlights.map(highlight => <li key={highlight}>{highlight}</li>)}
            </ul>
            <div className="changelog-links">
              {entry.links.map(link => (
                <Link key={link.href} href={link.href}>{link.label} <span aria-hidden="true">→</span></Link>
              ))}
            </div>
          </article>
        </li>
      ))}
    </ol>
  );
}

export default function ChangelogPage() {
  const { released, development } = changelogForOrigin(process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN);
  return (
    <PublicShell>
      <main id="main" className="changelog-page mx-auto max-w-6xl px-4 sm:px-6">
        <header className="changelog-hero">
          <p className="changelog-eyebrow">Release notes</p>
          <h1>What’s new at Hookstride.</h1>
          <p>Product launches, developer improvements and fixes. Follow the changes that help you build and operate reliable event-driven systems.</p>
          <div className="changelog-hero-links">
            <Link href="/docs">Documentation <span aria-hidden="true">→</span></Link>
            <Link href="/support">Share feedback <span aria-hidden="true">→</span></Link>
          </div>
        </header>
        {development.length > 0 && (
          <section className="changelog-section" aria-labelledby="development-updates">
            <div className="changelog-section-heading">
              <p className="changelog-preview-marker">Development preview · not released to production</p>
              <h2 id="development-updates">Preview updates</h2>
              <p>These changes are available on the development website for evaluation. They are not production release announcements.</p>
            </div>
            <ReleaseTimeline entries={development} />
          </section>
        )}
        <section className="changelog-section" aria-labelledby="released-updates">
          <div className="changelog-section-heading">
            <h2 id="released-updates">Released updates</h2>
            <p>Customer-facing changes released on the public website or service.</p>
          </div>
          {released.length ? <ReleaseTimeline entries={released} /> :
            <p className="changelog-empty">Release notes will appear here as updates are published.</p>}
        </section>
        <aside className="changelog-note" aria-label="Service status">
          <h2>Looking for real-time service updates?</h2>
          <p>Check the status page for current availability and incidents rather than release notes.</p>
          <a href="https://status.hookstride.com/">Service status <span aria-hidden="true">↗</span></a>
        </aside>
      </main>
    </PublicShell>
  );
}
