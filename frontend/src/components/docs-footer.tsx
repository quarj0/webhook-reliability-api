import Link from "next/link";
import catalog from "@/data/api-catalog.json";

/**
 * Exact footer structure and copy from the Django production docs template
 * (apps/webhooks/templates/docs/index.html).
 */
export function DocsFooter({
  overviewHref = "#overview",
}: {
  overviewHref?: string;
}) {
  return (
    <footer className="page-footer">
      <span>
        <strong>W.</strong> Hookstride
      </span>
      <span>Built for dependable systems · {catalog.version}</span>
      <Link href="/privacy">Privacy</Link>
      <Link href="/terms">Terms</Link>
      <Link href="/billing-policy">Billing</Link>
      <Link href="/cookies">Cookies</Link>
      <Link href="/security-policy">Security</Link>
      <Link href="/support">Support</Link>
      <a href={overviewHref}>Back to top ↑</a>
    </footer>
  );
}
