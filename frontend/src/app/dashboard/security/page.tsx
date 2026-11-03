import Link from "next/link";
import { RecoveryCodeRotation } from "@/components/recovery-code-rotation";
import { redirect } from "next/navigation";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export default async function AuthenticatorSecurityPage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let status: { enabled: boolean; email: string } | null = null;
  try {
    const response = await djangoFetch("/control/v1/security/authenticator/", {}, token);
    if (response.status === 401 || response.status === 403) redirect("/login");
    if (!response.ok) throw new Error("Status unavailable");
    status = await response.json() as { enabled: boolean; email: string };
  } catch (error) {
    if (error && typeof error === "object" && "digest" in error) throw error;
    return <div className="workspace-main"><p role="alert" className="inline-error">Authenticator status could not be loaded. Try again.</p></div>;
  }
  return <div className="workspace-main">
    <header className="workspace-heading">
      <div><Link href="/dashboard" className="workspace-back">← Overview</Link>
        <p className="kicker">ACCOUNT SECURITY</p>
        <h1>Authenticator</h1>
        <p>Keep your workspace protected with an authenticator app and single-use recovery codes.</p>
      </div><span className="workspace-badge">{status.enabled ? "MFA enabled" : "MFA not enrolled"}</span>
    </header>
    <section className="workspace-card">
      <div className="workspace-card-head"><div><h2>{status.enabled ? "Your authenticator is active" : "Authenticator setup is pending"}</h2>
        <p>{status.enabled ? "Two-step verification is enabled for "+status.email+"."
          : "No authenticator is enrolled for "+status.email+"."}</p></div>
        <span className="workspace-badge">{status.enabled ? "✓ Protected" : "Setup required"}</span>
      </div>
      <p className="workspace-note">{status.enabled
        ? "For security, Hookstride never displays your enrolled authenticator secret after setup. You'll use the authenticator or an unused recovery code during a new privileged sign-in."
        : "Owner and administrator operations require authenticator verification. You must complete the verified enrollment flow at sign-in before accessing privileged operations."}</p>
    </section>
    {status.enabled && <RecoveryCodeRotation />}
    <section className="workspace-card">
      <div className="workspace-card-head"><div><h2>Recovery and account access</h2>
        <p>Existing recovery codes cannot be retrieved after they are shown. You can generate a replacement set after MFA verification; this invalidates the previous codes.</p></div></div>
      <p>If you saved your recovery codes, keep them in a password manager or other secure location.
        If both your authenticator and recovery codes are unavailable, contact support for independent identity review.
        Email sign-in by itself cannot reset MFA.</p>
      <Link className="workspace-button" href="/support?topic=account#send-message">Contact account support →</Link>
    </section>
    <section className="workspace-card">
      <div className="workspace-card-head"><div><h2>Security guidance</h2>
        <p>Keep recovery codes private and never paste them into a support message.</p></div></div>
      <p>If you still have an authenticator or unused recovery code, you can rotate recovery codes above. Authenticator replacement and MFA reset after loss of both factors require verified support recovery.
        Your account protection remains active until an authorised recovery process is completed.</p>
    </section>
  </div>;
}
