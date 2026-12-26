import Link from "next/link";

const groups = [
  { title: "Product", links: [["/how-it-works", "Webhook infrastructure"], ["/integrations", "Integrations"], ["/pricing", "Pricing"], ["/use-cases", "Use cases"], ["/compare", "Compare"]] },
  { title: "Tools & references", links: [["/docs", "Documentation"], ["/docs#cli-console", "CLI & console"], ["/docs#language-sdks", "Language SDKs"], ["/docs/reference", "API reference"], ["/tools", "Developer tools"], ["/docs/performance", "Performance"]] },
  { title: "Learn", links: [["/docs#quickstart", "Quickstart"], ["/docs#send-events", "Send webhooks"], ["/docs#receive-webhooks", "Receive webhooks"], ["/docs#authentication", "Authentication & API keys"], ["/docs#payload-transformation", "Routing & transformations"], ["/guides/at-least-once-delivery-and-idempotency", "Delivery & idempotency guide"], ["/billing-policy#main", "Billing & usage"]] },
  { title: "Resources", links: [["/changelog", "Changelog"], ["/support", "Contact support"], ["https://discord.gg/G9TPsSbcrf", "Discord community"], ["https://status.hookstride.com/", "Service status"]] },
  { title: "Legal & compliance", links: [["/terms", "Terms of Service"], ["/privacy", "Privacy Policy"], ["/billing-policy", "Billing & refunds"], ["/acceptable-use", "Acceptable use"], ["/cookies", "Cookies & storage"], ["/data-processing", "Data Processing Addendum"], ["/subprocessors", "Subprocessors"], ["/security-policy", "Security & vulnerability reporting"], ["/security", "Security model"]] },
] as const;

export function PublicFooter({ compact = false, versionLabel, overviewHref }: { compact?: boolean; versionLabel?: string; overviewHref?: string }) {
  return (
    <footer className={`public-footer ${compact ? "mt-16" : "bg-[#09090b]"} border-t border-zinc-800/80`}>
      <div className={`mx-auto ${compact ? "py-9" : "max-w-6xl px-4 py-12 sm:px-6"} text-xs`}>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link href="/" className="inline-flex items-center gap-2.5 text-base font-semibold tracking-tight text-zinc-100" aria-label="Hookstride home">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src="/mark.svg" alt="" width={28} height={28} className="h-7 w-7 rounded-lg" />
              <span>Hookstride<span className="text-[#ff8b65]">.</span></span>
            </Link>
            <p className="mt-2 text-zinc-400">© {new Date().getFullYear()} Hookstride. All rights reserved.</p>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-zinc-400">
            {!compact && <div style={{backgroundColor:"#09090b",borderRadius:8,padding:4,maxWidth:"100%"}}><iframe src="https://status.hookstride.com/badge?theme=dark" title="Hookstride production status" width={250} height={30} loading="lazy" referrerPolicy="no-referrer" sandbox="allow-scripts allow-same-origin allow-popups" style={{display:"block",border:0,colorScheme:"normal",maxWidth:"100%"}} /></div>}
            {versionLabel && <span className="font-mono">{versionLabel}</span>}
            {overviewHref && <a href={overviewHref} className="text-orange-400 hover:underline">Back to top ↑</a>}
          </div>
        </div>
        <nav aria-label="Footer navigation" className="mt-9 grid grid-cols-2 gap-x-5 gap-y-8 sm:grid-cols-3 xl:grid-cols-5">
          {groups.map(group => (
            <section key={group.title} className="min-w-0">
              <h2 className="mb-3 font-semibold text-zinc-100">{group.title}</h2>
              <ul className="space-y-2.5">
                {group.links.map(([href, label]) => (
                  <li key={href}>
                    {href.startsWith("https://") ? (
                      <a href={href} className="block break-words leading-relaxed text-zinc-400 hover:text-zinc-100 hover:underline">{label}</a>
                    ) : (
                      <Link href={href} className="block break-words leading-relaxed text-zinc-400 hover:text-zinc-100 hover:underline">{label}</Link>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </nav>
      </div>
    </footer>
  );
}
