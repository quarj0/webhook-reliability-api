import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "How Hookstride works" };

const steps = [
  ["Your backend confirms an event", "For example, a booking service confirms reservation BK-1042. Hookstride does not decide whether the booking was successful."],
  ["Send it to Hookstride", "Your backend sends booking.confirmed with a project-scoped API key, a destination UUID and an idempotency key."],
  ["Hookstride delivers securely", "The event is stored before an asynchronous HTTP POST. Your receiver verifies its HMAC signature and event ID."],
  ["Observe and recover", "Transient failures are retried. Your dashboard shows delivery attempts, errors and replay controls."],
];
export default function HowPage() {
  return <div><header className="wrap flex items-center justify-between py-7">
    <Link className="brand" href="/">HOOKSTRIDE<span>.</span></Link>
    <Link href="/docs" className="btn secondary">Developer docs</Link>
  </header><main className="wrap py-14 pb-24">
    <p className="text-sm uppercase tracking-widest text-emerald-300">How it works</p>
    <h1 className="mt-5 max-w-4xl text-4xl font-extrabold tracking-tight md:text-6xl">
      Reliable backend events, without rebuilding delivery infrastructure.</h1>
    <p className="muted mt-6 max-w-3xl text-lg leading-8">Hookstride helps one service notify
      another reliably. It is not a payment processor, identity verification provider
      or replacement for your business logic.</p>
    <div className="mt-12 grid gap-5 md:grid-cols-2">{steps.map(([title,description],i)=>
      <article className="panel p-7" key={title}>
        <span className="text-sm font-bold text-emerald-300">STEP {i+1}</span>
        <h2 className="mt-4 text-xl font-bold">{title}</h2>
        <p className="muted mt-3 leading-7">{description}</p>
      </article>)}</div>
    <p className="muted mt-9 max-w-2xl leading-7">Webhook delivery is asynchronous and at least
      once. Receivers must verify signatures and handle duplicate deliveries safely.</p>
    <Link href="/docs" className="btn mt-8">Read the integration guide</Link>
  </main></div>;
}
