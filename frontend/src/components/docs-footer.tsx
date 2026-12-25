import Link from "next/link";
import catalog from "@/data/api-catalog.json";

export function DocsFooter({
  overviewHref = "/docs#overview",
  versionLabel = `API ${catalog.version}`,
}: {
  overviewHref?: string;
  versionLabel?: string;
}) {
  return (
    <footer className="mt-16 border-t border-zinc-800/80 pt-8 pb-12 text-xs text-zinc-500">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-2 font-medium text-zinc-200">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/mark.svg" alt="" width={20} height={20} className="h-5 w-5 rounded" />
            Hookstride<span className="text-[#ff8b65]">.</span>
          </span>
          <span className="text-zinc-600">•</span>
          <span className="font-mono text-[11px] text-zinc-400">
            {versionLabel}
          </span>
        </div>

        <nav className="flex flex-wrap items-center gap-x-5 gap-y-2" aria-label="Footer links">
          <Link href="/privacy" className="hover:text-zinc-200 transition-colors">Privacy</Link>
          <Link href="/terms" className="hover:text-zinc-200 transition-colors">Terms</Link>
          <Link href="/billing-policy" className="hover:text-zinc-200 transition-colors">Billing</Link>
          <Link href="/cookies" className="hover:text-zinc-200 transition-colors">Cookies</Link>
          <Link href="/security-policy" className="hover:text-zinc-200 transition-colors">Security</Link>
          <Link href="/support" className="hover:text-zinc-200 transition-colors">Support</Link>
          <a href={overviewHref} className="font-mono text-orange-400 hover:text-orange-300">
            Top ↑
          </a>
        </nav>
      </div>
    </footer>
  );
}
