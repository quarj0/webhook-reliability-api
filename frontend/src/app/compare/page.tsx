import { publicMetadata } from "@/lib/public-metadata";
import { AcquisitionPage, AcquisitionIndex } from "@/components/acquisition-page";
const title="Compare webhook infrastructure";
const description="Evaluate managed webhook services and building your own delivery system.";
export const metadata=publicMetadata(title,description,"/compare");
export default function Page(){return <AcquisitionPage title={title} description={description} eyebrow="COMPARISONS"><AcquisitionIndex kind="compare" /></AcquisitionPage>;}
