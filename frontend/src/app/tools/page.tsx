import Link from "next/link";
import { publicMetadata } from "@/lib/public-metadata";
import { AcquisitionPage } from "@/components/acquisition-page";
import { developerTools } from "@/lib/acquisition";
const title="Free webhook developer tools";const description="Generate HMAC signatures, validate JSON, calculate retry backoff and generate idempotency keys in your browser.";
export const metadata=publicMetadata(title,description,"/tools");
export default function Page(){return <AcquisitionPage title={title} description={description} eyebrow="DEVELOPER TOOLS"><section className="acq-section"><p>These utilities run locally in your browser. Use synthetic samples and disposable secrets; never paste production credentials into any web tool.</p><div className="intro-cards">{developerTools.map(t=><article key={t.slug}><h2>{t.title}</h2><p>{t.description}</p><Link className="text-link" href={"/tools/"+t.slug}>Open tool →</Link></article>)}</div></section></AcquisitionPage>;}
