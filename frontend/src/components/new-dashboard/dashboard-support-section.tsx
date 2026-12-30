"use client";

import Link from "next/link";
import { isPublicAccountId } from "@/lib/account-profile";
import { DashboardSupportWidget } from "@/components/support-widget";

export function DashboardSupportSection({ accountId }: { accountId: string | null }) {
  if (!isPublicAccountId(accountId))
    return <p role="status" className="text-xs text-zinc-400">Account support could not verify this session.</p>;
  return <section aria-labelledby="dashboard-support-heading" className="space-y-3 rounded-xl border border-zinc-800 bg-[#111113] p-4">
    <h2 id="dashboard-support-heading" className="text-sm font-semibold text-zinc-100">Account support</h2>
    <p className="max-w-prose text-xs text-zinc-400">Get help with Hookstride or continue a support ticket. The chat is tied to your signed-in account. Starting a chat here does not attach a project or its payloads.</p>
    <div className="flex flex-wrap items-center gap-3 text-xs">
      <button type="button" className="rounded-lg bg-indigo-600 px-3 py-2 font-medium text-white hover:bg-indigo-500"
        aria-haspopup="dialog" onClick={() => window.dispatchEvent(new Event("hookstride:open-human-support"))}>Contact support</button>
      <Link href="/docs" className="text-indigo-300 underline">Documentation</Link>
    </div>
    <DashboardSupportWidget accountId={accountId} />
  </section>;
}
