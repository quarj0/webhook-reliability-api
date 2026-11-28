import Link from "next/link";
import { redirect } from "next/navigation";

import { ManagementTokenManager } from "@/components/management-token-manager";
import type { ManagementCredential } from "@/components/management-token-manager";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Control token" };
type TokenHistory = {
  tokens: ManagementCredential[];
  has_more: boolean;
  next_page: number | null;
};

export default async function ControlTokenPage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let history: TokenHistory | null = null;
  let legacyMode = false;
  try {
    const response = await djangoFetch(
      "/control/v1/security/management-tokens/",
      {},
      token,
    );
    if (response.status === 401) redirect("/login");
    if (response.status === 404) {
      // The frontend may deploy before the matching Django backend.
      // Preserve existing token issuance while history is unavailable.
      legacyMode = true;
      history = { tokens: [], has_more: false, next_page: null };
    } else if (response.status !== 403) {
      if (!response.ok) throw new Error("Token history unavailable");
      history = (await response.json()) as TokenHistory;
    }
  } catch (error) {
    if (error && typeof error === "object" && "digest" in error) throw error;
    return (
      <div className="workspace-main">
        <p role="alert" className="inline-error">
          Management token history could not be loaded. Try again.
        </p>
      </div>
    );
  }
  if (!history)
    return (
      <div className="workspace-main">
        <header className="workspace-heading">
          <h1>Control API access</h1>
        </header>
        <section className="workspace-card">
          <p>Turn on two-step verification to manage Control API tokens.</p>
          <Link className="workspace-button" href="/dashboard/security">
            Open Authenticator
          </Link>
        </section>
      </div>
    );
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link href="/dashboard" className="workspace-back">
            ← Overview
          </Link>
          <p className="kicker">SECURITY &amp; INTEGRATIONS</p>
          <h1>Control API access</h1>
          <p>Issue, identify and revoke account-wide management tokens.</p>
        </div>
        <span className="workspace-badge">MFA protected</span>
      </header>
      <ManagementTokenManager
        initialTokens={history.tokens}
        hasMore={history.has_more}
        nextPage={history.next_page}
        legacyMode={legacyMode}
      />
      <Link className="workspace-back" href="/docs#control">
        Control API documentation ↗
      </Link>
    </div>
  );
}
