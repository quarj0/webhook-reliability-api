import type { ReactNode } from "react";
import Link from "next/link";
import { PublicShell } from "@/components/public-shell";
import { comparisons, useCases, guidePath } from "@/lib/acquisition";
import "./acquisition.css";

export function AcquisitionPage({ title, description, eyebrow, children }: {title:string;description:string;eyebrow:string;children:ReactNode}) {
  return <PublicShell><main id="main" className="acq-page">
    <section className="page-hero section"><div className="container"><div className="section-intro"><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{description}</p></div></div></section>
    <div className="container acq-body">{children}
      <section className="acq-section"><h2>Start building with Hookstride</h2><p>Create a project, connect a destination and send your first event.</p><div className="hero-buttons"><Link href="/login" className="button button-dark">Start free →</Link><Link href="/docs#quickstart" className="button button-outline">Read the quickstart</Link><Link href="/#pricing" className="text-link">View current plans →</Link></div></section>
      <nav className="acq-section" aria-label="Related resources"><h2>Explore more</h2><ul className="acq-links"><li><Link href="/security">Security model</Link></li><li><Link href="/compare">Compare webhook infrastructure</Link></li><li><Link href="/use-cases">Webhook use cases</Link></li><li><Link href="/tools">Free developer tools</Link></li><li><Link href={guidePath}>At-least-once delivery guide</Link></li></ul></nav>
    </div>
  </main></PublicShell>;
}
export function AcquisitionIndex({kind}:{kind:"compare"|"use-cases"}) {
  const items=kind==="compare"?comparisons:useCases;
  return <div className="intro-cards">{items.map(item=><article key={item.slug}><h2>{item.title}</h2><p>{item.description}</p><Link className="text-link" href={"/"+kind+"/"+item.slug}>Read {item.title} →</Link></article>)}</div>;
}
export function AcquisitionFaq({questions}:{questions:readonly {question:string;answer:string}[]}) {
  const schema={"@context":"https://schema.org","@type":"FAQPage",mainEntity:questions.map(({question,answer})=>({"@type":"Question",name:question,acceptedAnswer:{"@type":"Answer",text:answer}}))};
  return <section className="acq-section"><h2>Frequently asked questions</h2>{questions.map(({question,answer})=><details key={question}><summary>{question}</summary><p>{answer}</p></details>)}<script type="application/ld+json" dangerouslySetInnerHTML={{__html:JSON.stringify(schema).replace(/</g,"\\u003c")}} /></section>;
}
