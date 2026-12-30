import catalog from "@/data/api-catalog.json";
import { PublicFooter } from "@/components/public-footer";

export function DocsFooter({
  overviewHref = "/docs#overview",
  versionLabel = `API ${catalog.version}`,
}: {
  overviewHref?: string;
  versionLabel?: string;
}) {
  return <PublicFooter compact overviewHref={overviewHref} versionLabel={versionLabel} />;
}
