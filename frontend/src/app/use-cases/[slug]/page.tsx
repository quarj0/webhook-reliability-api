import { notFound } from "next/navigation";
import { publicMetadata } from "@/lib/public-metadata";
import { useCases, sendExample } from "@/lib/acquisition";
import { AcquisitionPage, AcquisitionFaq } from "@/components/acquisition-page";
import { AcquisitionCode } from "@/components/acquisition-code";
type Props={params:Promise<{slug:string}>};
export function generateStaticParams(){return useCases.map(({slug})=>({slug}));}
export async function generateMetadata({params}:Props){const {slug}=await params;const item=useCases.find(x=>x.slug===slug);if(!item)notFound();return publicMetadata(item.title,item.description,"/use-cases/"+slug);}
export default async function Page({params}:Props){
 const {slug}=await params; const item=useCases.find(x=>x.slug===slug);if(!item)notFound();
 return <AcquisitionPage title={item.title} description={item.description} eyebrow="WEBHOOK USE CASE">
 {item.incoming&&<p className="acq-early">Early access · Check availability in your project</p>}
 <section className="acq-section"><h2>The problem</h2><p>{item.problem}</p><h2>How Hookstride helps</h2><p>{item.solution}</p></section>
 <section className="acq-section"><h2>Example: <code>{item.event}</code></h2>
 <AcquisitionCode label={item.incoming?"Synthetic provider payload (JSON)":"Send from your backend (cURL)"} code={item.incoming?JSON.stringify(item.payload,null,2):sendExample(item.event,item.payload,item.key)} />
 {item.incoming?<><p>For a receiver-side verification implementation, see <a href="/docs#receive-webhooks">the raw-body signature verification code</a>. Configure the real provider using <a href="/integrations">incoming integration instructions</a>.</p><AcquisitionCode label="Compute the expected Hookstride signature (Python)" code={'import hashlib, hmac\n\n# raw_body: the exact received bytes; timestamp: received header\nexpected = "v1=" + hmac.new(\n    secret.encode(), timestamp.encode() + b"." + raw_body,\n    hashlib.sha256,\n).hexdigest()\n# Check freshness and use hmac.compare_digest(expected, provided).'} /></>:<p>Replace the destination UUID and set your project API key in your server environment. Reuse the same key and payload for retries of the same logical submission.</p>}
 <p>{item.note}</p></section>
 <AcquisitionFaq questions={[{question:"What happens if my receiver is unavailable?",answer:"Eligible failures are retried with backoff. Inspect delivery attempts and replay eligible retained events after repairing the receiver. Retries have limits."},{question:"Can I assume the event is processed exactly once?",answer:"No. Verify signatures, durably accept events and deduplicate business effects, including deliberate replays."}]} />
 </AcquisitionPage>;
}
