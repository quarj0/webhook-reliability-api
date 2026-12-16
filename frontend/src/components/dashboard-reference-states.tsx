import { FolderKanban, Layers, Mail, Plus, Send, ShieldCheck, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

const primary = "inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-medium text-white shadow-sm shadow-indigo-500/20 hover:bg-indigo-500 cursor-pointer";
const secondary = "inline-flex items-center gap-1.5 rounded-xl border border-[var(--console-border)] bg-[var(--console-canvas)] px-4 py-2.5 text-xs text-[var(--console-text)] hover:bg-[var(--console-panel)] cursor-pointer";

export function DashboardNoProjects({ onCreate, onManage, createHref, manageHref, workspaceReady = true }: {
  onCreate?: () => void;
  onManage?: () => void;
  createHref?: string;
  manageHref?: string;
  workspaceReady?: boolean;
}) {
  const canCreate = Boolean(onCreate || createHref);
  const cta = <><Plus size={16} aria-hidden="true" />Create First Project</>;
  return (
    <section data-dashboard-no-projects className="mx-auto my-8 max-w-2xl space-y-5 rounded-2xl border border-[var(--console-border)] bg-[var(--console-panel)] p-8 text-center sm:p-12">
      <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-indigo-500/30 bg-indigo-500/15 text-[var(--console-accent)]">
        <FolderKanban size={24} aria-hidden="true" />
      </div>
      <div className="space-y-2">
        <span className="rounded-full border border-[var(--console-border)] bg-[var(--console-canvas)] px-2.5 py-0.5 font-mono text-[11px] text-[var(--console-muted)]">
          {workspaceReady ? "Workspace Ready • 0 Active Projects" : "0 Accessible Projects"}
        </span>
        <h2 className="text-lg font-semibold text-[var(--console-text)] sm:text-xl">
          {canCreate ? "Create your first project to start routing webhooks" : "No accessible projects yet"}
        </h2>
        <p className="mx-auto max-w-lg text-xs leading-relaxed text-[var(--console-muted)] sm:text-sm">
          {canCreate
            ? "Projects isolate your inbound ingestion URLs, outbound destination endpoints, HMAC signing secrets, and searchable event logs."
            : "Ask a workspace administrator to create a project or invite you to an existing one."}
        </p>
      </div>
      <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
        {createHref ? <a href={createHref} className={primary}>{cta}</a> : onCreate ? <button type="button" onClick={onCreate} className={primary}>{cta}</button> : null}
        {manageHref ? <a href={manageHref} className={secondary}>Open Projects Settings</a> : onManage ? <button type="button" onClick={onManage} className={secondary}>Open Projects Settings</button> : null}
      </div>
    </section>
  );
}

export function DashboardFeatureUnavailable({ title, description, icon: Icon, controls }: {
  title: string;
  description: string;
  icon: LucideIcon;
  controls?: ReactNode;
}) {
  return (
    <section className="mx-auto my-6 max-w-2xl space-y-4 rounded-2xl border border-amber-500/35 bg-[var(--console-panel)] p-8 text-center sm:p-10">
      <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-amber-500/30 bg-amber-500/15 text-[var(--hs-test-mode)]">
        <Icon size={24} aria-hidden="true" />
      </div>
      <div className="space-y-1.5">
        <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 font-mono text-[11px] text-[var(--hs-test-mode)]">Unavailable</span>
        <h2 className="text-base font-semibold text-[var(--console-text)] sm:text-lg">{title}</h2>
        <p className="mx-auto max-w-lg text-xs leading-relaxed text-[var(--console-muted)] sm:text-sm">{description}</p>
      </div>
      {controls && <fieldset disabled className="grid min-w-0 gap-3 text-left text-xs text-[var(--console-muted)] [&_input]:w-full [&_input]:rounded-lg [&_input]:border [&_input]:border-[var(--console-border)] [&_input]:p-2 [&_select]:w-full [&_select]:rounded-lg [&_select]:border [&_select]:border-[var(--console-border)] [&_select]:p-2 disabled:opacity-65">{controls}</fieldset>}
    </section>
  );
}

export function CustomerPortalUnavailable() {
  return <DashboardFeatureUnavailable
    icon={Layers}
    title="Customer-Facing Webhook Portal"
    description="Customer portal sessions and subscription controls are not available in this deployment."
    controls={<>
      <label className="workspace-field"><span>Merchant receiving URL</span><input type="url" placeholder="Requires the Customer Portal API" /></label>
      <label className="workspace-field"><span>Event subscriptions</span><select><option>Requires the Customer Portal API</option></select></label>
      <button type="button" className="workspace-button workspace-button-alt"><Send size={14} aria-hidden="true" /> Send Customer Test Event</button>
    </>}
  />;
}

export function DashboardUnavailableAccountControls() {
  return <>
    <DashboardFeatureUnavailable
      icon={Mail}
      title="Change Email Address"
      description="Changing your primary email address isn't available in the dashboard yet."
      controls={<label><span>New email address</span><input type="email" placeholder="Enter a new email address" /></label>}
    />
    <DashboardFeatureUnavailable
      icon={ShieldCheck}
      title="Active Sign-In Sessions"
      description="Listing or revoking all account sessions isn't available in the dashboard yet."
      controls={<button type="button" className="workspace-button workspace-button-alt">Revoke session</button>}
    />
  </>;
}

export function DashboardUnavailableSecurityControls() {
  return <DashboardFeatureUnavailable
    icon={ShieldCheck}
    title="Delivery Network Hardening"
    description="These platform protections cannot be changed from the dashboard."
    controls={<>
      <button type="button" className="workspace-button workspace-button-alt">Private-network blocklist</button>
      <button type="button" className="workspace-button workspace-button-alt">Sensitive header redaction</button>
    </>}
  />;
}
