import { publicMetadata } from "@/lib/public-metadata";
import { CompetitorComparisonIndex } from "@/components/competitor-comparison";
const title="Compare webhook infrastructure";
const description="See how Hookstride compares for sending, routing and monitoring webhooks.";
export const metadata=publicMetadata(title,description,"/compare");
export default function Page(){return <CompetitorComparisonIndex includeBuildGuide />;}
