import { notFound } from "next/navigation";
import { CompetitorComparisonPage } from "@/components/competitor-comparison";
import { competitorComparisons } from "@/lib/competitor-comparisons";
import { publicMetadata } from "@/lib/public-metadata";

type Props = { params: Promise<{ slug: string }> };

export function generateStaticParams() {
  return competitorComparisons.map(({ slug }) => ({ slug }));
}

async function getComparison(params: Props["params"]) {
  const { slug } = await params;
  const comparison = competitorComparisons.find((item) => item.slug === slug);
  if (!comparison) notFound();
  return comparison;
}

export async function generateMetadata({ params }: Props) {
  const { title, description, slug } = await getComparison(params);
  return publicMetadata(title, description, "/compare/" + slug);
}

export default async function Page({ params }: Props) {
  return <CompetitorComparisonPage comparison={await getComparison(params)} />;
}
