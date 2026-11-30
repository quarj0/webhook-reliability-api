import Link from "next/link";
import { AuthenticatorSettings } from "@/components/authenticator-settings";
import { RecoveryCodeRotation } from "@/components/recovery-code-rotation";
import { redirect } from "next/navigation";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Authenticator" };
type AuthenticatorStatus = {
  enabled: boolean;
  email: string;
  can_disable?: boolean;
};

export default async function AuthenticatorSecurityPage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let status: AuthenticatorStatus;
  try {
    const response = await djangoFetch(
      "/control/v1/security/authenticator/",
      {},
      token,
    );
    if (response.status === 401 || response.status === 403) redirect("/login");
    if (!response.ok) throw new Error("Status unavailable");
    status = (await response.json()) as AuthenticatorStatus;
    if (!status) throw new Error("Status unavailable");
  } catch (error) {
    if (error && typeof error === "object" && "digest" in error) throw error;
    return (
      <div className="workspace-main">
        <p role="alert" className="inline-error">
          Authenticator status could not be loaded. Try again.
        </p>
      </div>
    );
  }
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link href="/dashboard" className="workspace-back">
            ← Overview
          </Link>
          <p className="kicker">ACCOUNT SECURITY</p>
          <h1>Authenticator</h1>
        </div>
        <span className="workspace-badge">
          {status.enabled
            ? "Two-step verification on"
            : "Two-step verification off"}
        </span>
      </header>
      <section className="workspace-card">
        <div className="workspace-card-head">
          <div>
            <h2>
              {status.enabled
                ? "Your authenticator is active"
                : "Set up an authenticator"}
            </h2>
            <p>
              {status.enabled
                ? "Two-step verification is enabled for " + status.email + "."
                : "No authenticator is enrolled for " + status.email + "."}
            </p>
          </div>
          <span className="workspace-badge">
            {status.enabled ? "✓ Protected" : "Recommended"}
          </span>
        </div>
        <p className="workspace-note">
          {status.enabled
            ? "Use your authenticator or an unused recovery code for privileged sign-in."
            : "An authenticator protects account access and enables Control token management."}
        </p>
        <AuthenticatorSettings
          enabled={status.enabled}
          canDisable={status.can_disable === true}
        />
      </section>
      {status.enabled && <RecoveryCodeRotation />}
      {status.enabled && (
        <section className="workspace-card">
          <div className="workspace-card-head">
            <div>
              <h2>Recovery and account access</h2>
              <p>
                Existing recovery codes cannot be retrieved after they are
                shown. You can generate a replacement set after MFA
                verification; this invalidates the previous codes.
              </p>
            </div>
          </div>
          <p>
            If you saved your recovery codes, keep them in a password manager or
            other secure location. If both your authenticator and recovery codes
            are unavailable, contact support for independent identity review.
            Email sign-in by itself cannot reset MFA.
          </p>
          <p>Never share recovery codes with support.</p>
          <Link
            className="workspace-button"
            href="/support?topic=account#send-message"
          >
            Contact account support →
          </Link>
        </section>
      )}
    </div>
  );
}
