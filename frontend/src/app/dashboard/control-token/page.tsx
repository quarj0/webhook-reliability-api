import Link from "next/link";
import { redirect } from "next/navigation";

import { ManagementTokenManager } from "@/components/management-token-manager";
import type { ManagementCredential } from "@/components/management-token-manager";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export default async function ControlTokenPage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let history: { tokens: ManagementCredential[]; has_more: boolean };
  try {
    const response = await djangoFetch(
      "/control/v1/security/management-tokens/", {}, token,
    );
    if (response.status === 401 || response.status === 403) redirect("/login");
    if (!response.ok) throw new Error("Token history unavailable");
    history = (await response.json()) as typeof history;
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
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link href="/dashboard" className="workspace-back">← Overview</Link>
          <p className="kicker">SECURITY &amp; INTEGRATIONS</p>
          <h1>Control API access</h1>
          <p>Issue, identify and revoke account-wide management tokens.</p>
        </div>
        <span className="workspace-badge">MFA protected</span>
      </header>
      <ManagementTokenManager
        initialTokens={history.tokens}
        hasMore={history.has_more}
      />
      <Link className="workspace-back" href="/docs#control">
        Control API documentation ↗
      </Link>
    </div>
  );
}
