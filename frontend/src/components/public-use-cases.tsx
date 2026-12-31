import Link from "next/link";
import {
  ArrowRight, ArrowUpRight, CalendarCheck, CheckCircle2, Radio, Send,
  ShieldCheck, Workflow,
} from "lucide-react";
import { PublicShell } from "@/components/public-shell";
import { CopyIconButton } from "@/components/copy-icon-button";
import { sendExample, useCases } from "@/lib/acquisition";

type UseCase = (typeof useCases)[number];

const caseIcons = {
  "saas-webhooks": Send,
  "incoming-webhooks": Radio,
  "booking-order-payment-events": CalendarCheck,
} as const;

const verificationExample = `import hashlib, hmac

# raw_body: exact received bytes; timestamp: received header
expected = "v1=" + hmac.new(
    secret.encode(), timestamp.encode() + b"." + raw_body,
    hashlib.sha256,
).hexdigest()
# Check freshness and use hmac.compare_digest(expected, provided).`;

const questions = [
  { question: "What happens if my receiver is unavailable?", answer: "Eligible failures are retried with backoff. Inspect delivery attempts and replay eligible retained events after repairing the receiver. Retries have limits." },
  { question: "Can I assume the event is processed exactly once?", answer: "No. Verify signatures, durably accept events and deduplicate business effects, including deliberate replays." },
];

function CaseIcon({ slug }: { slug: UseCase["slug"] }) {
  const Icon = caseIcons[slug];
  return <Icon aria-hidden="true" className="h-5 w-5 text-orange-400" />;
}

function CodeExample({ label, code }: { label: string; code: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-zinc-800/90 bg-[#111113]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-2">
        <strong className="text-xs font-medium text-zinc-300">{label}</strong>
        <CopyIconButton value={code} label="Copy code" />
      </div>
      <pre tabIndex={0} aria-label={label} className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-zinc-200"><code>{code}</code></pre>
    </div>
  );
}

function ReleaseActions() {
  return (
    <section className="flex flex-wrap items-center justify-between gap-5 rounded-2xl border border-zinc-800/90 bg-[#111113] p-5 sm:p-7">
      <div className="space-y-1">
        <h2 className="text-xl font-semibold tracking-tight text-zinc-50">Start building with Hookstride</h2>
        <p className="text-sm text-zinc-400">Create a project, connect a destination and send your first event.</p>
      </div>
      <div className="flex flex-wrap gap-3">
        <Link href="/login?signup=1" className="inline-flex items-center gap-2 rounded-lg bg-orange-500 px-4 py-2.5 text-sm font-medium text-zinc-950">Get started <ArrowRight aria-hidden="true" className="h-4 w-4" /></Link>
        <Link href="/docs#quickstart" className="rounded-lg border border-zinc-800 bg-[#111113] px-4 py-2.5 text-sm font-medium text-zinc-200">Read the quickstart</Link>
      </div>
    </section>
  );
}

export function PublicUseCasesIndex() {
  return (
    <PublicShell>
      <main id="main" className="mx-auto max-w-6xl space-y-10 px-4 py-9 sm:px-6 sm:py-14">
        <section className="grid items-center gap-7 lg:grid-cols-12">
          <div className="max-w-2xl space-y-4 lg:col-span-7">
            <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">Use cases</span>
            <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-5xl">Webhook patterns for real applications.</h1>
            <p className="text-sm leading-relaxed text-zinc-400 sm:text-base">Explore practical ways to send signed events, verify incoming webhooks and recover delivery failures without tying your application to receiver uptime.</p>
            <Link href="#explore-use-cases" className="inline-flex items-center gap-2 rounded-lg bg-orange-500 px-5 py-2.5 text-sm font-medium text-zinc-950">Explore use cases <ArrowRight aria-hidden="true" className="h-4 w-4" /></Link>
          </div>
          <div className="space-y-3 rounded-2xl border border-zinc-800/90 bg-[#111113] p-5 lg:col-span-5" aria-label="Webhook delivery flow">
            <div className="flex items-center gap-2 text-xs font-medium text-zinc-300"><Workflow aria-hidden="true" className="h-4 w-4 text-orange-400" /> Delivery flow</div>
            {[
              ["01", "Receive or submit an event"],
              ["02", "Verify and route to a destination"],
              ["03", "Inspect attempts and recover failures"],
            ].map(([number, label]) => (
              <div key={number} className="flex items-center gap-3 rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-3">
                <span className="font-mono text-xs text-orange-400">{number}</span>
                <span className="text-sm text-zinc-200">{label}</span>
                <CheckCircle2 aria-hidden="true" className="ml-auto h-4 w-4 shrink-0 text-emerald-400" />
              </div>
            ))}
          </div>
        </section>
        <section id="explore-use-cases" aria-labelledby="use-cases-heading" className="scroll-mt-20 space-y-4">
          <div className="space-y-1">
            <h2 id="use-cases-heading" className="text-xl font-semibold tracking-tight text-zinc-50">Explore use cases</h2>
            <p className="text-sm text-zinc-400">Choose a guide for the architecture, example and delivery considerations.</p>
          </div>
          <ul className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {useCases.map(item => (
              <li key={item.slug} className="min-w-0">
                <Link href={`/use-cases/${item.slug}`} className="group flex h-full flex-col gap-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-5 transition-colors hover:border-orange-500/50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-orange-500">
                  <div className="flex items-center justify-between">
                    <span className="inline-flex rounded-lg border border-orange-500/25 bg-orange-500/10 p-2"><CaseIcon slug={item.slug} /></span>
                    <ArrowUpRight aria-hidden="true" className="h-4 w-4 text-zinc-500 group-hover:text-orange-400" />
                  </div>
                  <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">{item.incoming ? "Inbound routing" : "Outbound delivery"}</span>
                  <h3 className="text-lg font-semibold tracking-tight text-zinc-50">{item.title}</h3>
                  <p className="text-sm leading-relaxed text-zinc-400">{item.description}</p>
                  <span className="mt-auto inline-flex items-center gap-1 pt-2 text-sm font-medium text-orange-400">Read the guide <ArrowRight aria-hidden="true" className="h-4 w-4" /></span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
        <ReleaseActions />
      </main>
    </PublicShell>
  );
}

export function PublicUseCaseDetail({ item }: { item: UseCase }) {
  const code = item.incoming ? JSON.stringify(item.payload, null, 2) : sendExample(item.event, item.payload, item.key);
  const schema = { "@context": "https://schema.org", "@type": "FAQPage", mainEntity: questions.map(({ question, answer }) => ({ "@type": "Question", name: question, acceptedAnswer: { "@type": "Answer", text: answer } })) };
  return (
    <PublicShell>
      <main id="main" className="mx-auto max-w-6xl space-y-8 px-4 py-9 sm:px-6 sm:py-14">
        <nav aria-label="Breadcrumb" className="text-sm text-orange-400"><Link href="/use-cases">← All use cases</Link></nav>
        <header className="max-w-3xl space-y-4">
          <span className="inline-flex items-center gap-2 rounded-full border border-orange-500/25 bg-orange-500/10 px-3 py-1 font-mono text-[11px] text-orange-400"><CaseIcon slug={item.slug} /> {item.incoming ? "Inbound routing" : "Outbound delivery"}</span>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">{item.title}</h1>
          <p className="text-sm leading-relaxed text-zinc-400 sm:text-base">{item.description}</p>
        </header>
        <section aria-label="Architecture overview" className="grid gap-3 md:grid-cols-2">
          {[["The problem", item.problem], ["How Hookstride helps", item.solution]].map(([title, body]) => (
            <article key={title} className="space-y-2 rounded-xl border border-zinc-800/90 bg-[#111113] p-5">
              <h2 className="text-lg font-semibold text-zinc-50">{title}</h2>
              <p className="text-sm leading-relaxed text-zinc-400">{body}</p>
            </article>
          ))}
        </section>
        <section className="min-w-0 space-y-4">
          <h2 className="text-xl font-semibold text-zinc-50">Example: <code className="break-all text-orange-400">{item.event}</code></h2>
          <CodeExample label={item.incoming ? "Synthetic provider payload (JSON)" : "Send from your backend (cURL)"} code={code} />
          {item.incoming ? (
            <>
              <p className="text-sm leading-relaxed text-zinc-400">See the <Link className="text-orange-400 underline" href="/docs#receive-webhooks">raw-body signature verification code</Link> and <Link className="text-orange-400 underline" href="/integrations">incoming integration instructions</Link>.</p>
              <CodeExample label="Compute the expected Hookstride signature (Python)" code={verificationExample} />
            </>
          ) : <p className="text-sm leading-relaxed text-zinc-400">Replace the destination UUID and set your project API key in your server environment. Reuse the same key and payload for retries of the same logical submission.</p>}
          <aside className="flex gap-3 rounded-xl border border-zinc-800 bg-[#111113] p-4 text-sm leading-relaxed text-zinc-300"><ShieldCheck aria-hidden="true" className="h-5 w-5 shrink-0 text-emerald-400" />{item.note}</aside>
        </section>
        <section className="space-y-3">
          <h2 className="text-xl font-semibold text-zinc-50">Frequently asked questions</h2>
          {questions.map(({ question, answer }) => (
            <details key={question} className="rounded-xl border border-zinc-800/90 bg-[#111113] px-4 py-3">
              <summary className="cursor-pointer text-sm font-medium text-zinc-200">{question}</summary>
              <p className="mt-3 text-sm leading-relaxed text-zinc-400">{answer}</p>
            </details>
          ))}
          <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(schema).replace(/</g, "\\u003c") }} />
        </section>
        <ReleaseActions />
      </main>
    </PublicShell>
  );
}
