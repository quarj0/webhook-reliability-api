import { publicMetadata } from "@/lib/public-metadata";
import { AcquisitionPage, AcquisitionIndex } from "@/components/acquisition-page";
const title="Webhook use cases"; const description="Practical examples for sending SaaS webhooks, receiving provider events and delivering business events.";
export const metadata=publicMetadata(title,description,"/use-cases");
export default function Page(){return <AcquisitionPage title={title} description={description} eyebrow="USE CASES"><AcquisitionIndex kind="use-cases" /></AcquisitionPage>;}
