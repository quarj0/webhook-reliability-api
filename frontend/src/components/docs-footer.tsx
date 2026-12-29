import { PublicFooter } from "@/components/public-footer";
import catalog from "@/data/api-catalog.json";
export function DocsFooter({ overviewHref = "#overview" }: { overviewHref?: string }) {
  return <PublicFooter compact versionLabel={catalog.version} overviewHref={overviewHref}/>;
}
