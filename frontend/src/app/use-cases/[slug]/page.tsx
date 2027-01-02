import { notFound } from "next/navigation";
import { publicMetadata } from "@/lib/public-metadata";
import { useCases } from "@/lib/acquisition";
import { PublicUseCaseDetail } from "@/components/public-use-cases";

type Props = { params: Promise<{ slug: string }> };

export function generateStaticParams() {
  return useCases.map(({ slug }) => ({ slug }));
}

export async function generateMetadata({ params }: Props) {
  const { slug } = await params;
  const item = useCases.find(entry => entry.slug === slug);
  if (!item) notFound();
  return publicMetadata(item.title, item.description, "/use-cases/" + slug);
}

export default async function Page({ params }: Props) {
  const { slug } = await params;
  const item = useCases.find(entry => entry.slug === slug);
  if (!item) notFound();
  return <PublicUseCaseDetail item={item} />;
}
