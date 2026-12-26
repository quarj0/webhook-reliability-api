/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
"use client";
import { DashboardDate } from "../dashboard-date";

import { Globe, Layers, Palette, Send } from "lucide-react";
import { FeaturePendingNotice } from "./ui-primitives";

export function CustomerPortalSection({
  activeEnvironment,
  currentPlanId = "free",
  portalBrandName = "Hookstride",
  portalAccentColor = "#6366f1",
  portalCustomDomain = "",
  setPortalBrandName,
  setPortalAccentColor,
  setPortalCustomDomain,
  setSelectedEventId,
  setRevealedSecrets,
  setActiveEnvironment,
  triggerToast,
  handleProbeEndpointReadiness,
  probingRoute,
  isSandboxEnv,
  portalMerchantUrl,
  portalSubscribedEvents,
  setPortalTestReceipt,
  portalTestReceipt,
  setPortalMerchantUrl,
  setPortalSubscribedEvents,
}) {
  const isPaidPlan = currentPlanId !== "free";
  const domainEntitlementLabel =
    currentPlanId === "team" || currentPlanId === "custom"
      ? "1 custom domain included"
      : currentPlanId === "flex"
        ? "Optional add-on ($5/yr)"
        : "Hookstride-branded only";

  return (
    <div className="space-y-4">
      {activeEnvironment === "Production" ? (
        <div className="space-y-4">
          <div className="rounded-xl bg-[#111113] border border-zinc-800/90 p-5 flex flex-wrap items-center justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <Layers className="w-4 h-4 text-indigo-400" />
                <h3 className="text-sm font-semibold text-zinc-100">
                  Customer Portal Branding &amp; Domains
                </h3>
                <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-mono text-[10px]">
                  {isPaidPlan ? "White-Label Ready" : "Free · Branded"}
                </span>
              </div>
              <p className="text-xs text-zinc-400">
                {isPaidPlan
                  ? `Configure brand name, logo, accent color, and custom domain (${domainEntitlementLabel}).`
                  : "Free workspaces use the standard Hookstride-branded portal. Upgrade to Flex+ for white-label branding."}
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                setSelectedEventId(null);
                setRevealedSecrets({});
                setActiveEnvironment("Testing");
                triggerToast(
                  "Switched to Testing",
                  "Customer Webhook Portal sandbox preview is now unlocked.",
                );
              }}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
            >
              Preview in Testing Sandbox
            </button>
          </div>

          <div className="rounded-xl bg-[#111113] border border-zinc-800/90 p-5 grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
            <div>
              <label
                htmlFor="portal-brand-name"
                className="text-zinc-400 block mb-1"
              >
                Portal Brand Name
              </label>
              <input
                id="portal-brand-name"
                type="text"
                disabled={!isPaidPlan}
                value={portalBrandName}
                onChange={(e) => setPortalBrandName?.(e.target.value)}
                className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100 disabled:opacity-50"
              />
            </div>

            <div>
              <label
                htmlFor="portal-accent-color"
                className="text-zinc-400 block mb-1 items-center gap-1.5"
              >
                <Palette className="w-3.5 h-3.5 text-indigo-400" />
                Accent Color
              </label>
              <div className="flex items-center gap-2">
                <input
                  id="portal-accent-color"
                  type="color"
                  disabled={!isPaidPlan}
                  value={portalAccentColor}
                  onChange={(e) => setPortalAccentColor?.(e.target.value)}
                  className="h-9 w-12 rounded border border-zinc-800 bg-[#09090b] cursor-pointer disabled:opacity-50"
                />
                <span className="font-mono text-zinc-300">
                  {portalAccentColor}
                </span>
              </div>
            </div>

            <div>
              <label
                htmlFor="portal-custom-domain"
                className="text-zinc-400 block mb-1 items-center gap-1.5"
              >
                <Globe className="w-3.5 h-3.5 text-indigo-400" />
                Custom Domain ({domainEntitlementLabel})
              </label>
              <input
                id="portal-custom-domain"
                type="text"
                disabled={!isPaidPlan}
                placeholder="webhooks.example.com"
                value={portalCustomDomain}
                onChange={(e) => setPortalCustomDomain?.(e.target.value)}
                className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 disabled:opacity-50"
              />
            </div>
          </div>
        </div>
      ) : (
        <>
          <FeaturePendingNotice
            title="Embeddable White-Label Customer Webhook Portal"
            endpointContract="POST /api/control/projects/{projectId}/portal-sessions"
            description="Preview and test the white-label customer portal experience below. Programmatic portal session tokens will activate once the endpoint is merged."
            onProbeEndpoint={() =>
              handleProbeEndpointReadiness(
                "/api/control/projects/{projectId}/portal-sessions",
              )
            }
            probing={probingRoute}
          />

          <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 pb-3">
              <div>
                <span className="text-[11px] font-mono uppercase text-zinc-500">
                  Interactive White-Label Sandbox
                </span>
                <h3 className="text-sm font-semibold text-zinc-100">
                  Merchant Webhook Settings (Customer View)
                </h3>
              </div>
              <button
                onClick={() => {
                  if (!isSandboxEnv) return;
                  let url;
                  try {
                    url = new URL(portalMerchantUrl);
                    if (
                      url.protocol !== "https:" ||
                      url.username ||
                      url.password
                    )
                      throw Error();
                  } catch {
                    triggerToast(
                      "Invalid merchant URL",
                      "Enter a valid HTTPS receiver URL.",
                    );
                    return;
                  }
                  const eventType = Object.keys(portalSubscribedEvents).find(
                    (type) => portalSubscribedEvents[type],
                  );
                  if (!eventType) {
                    triggerToast(
                      "No subscription",
                      "Select at least one event type before testing.",
                    );
                    return;
                  }
                  setPortalTestReceipt({
                    id: "portal_test_" + crypto.randomUUID(),
                    eventType,
                    receiver: url.toString(),
                    timestamp: new Date().toISOString(),
                    status: "Simulated",
                  });
                  triggerToast(
                    "Customer test simulated",
                    "A local portal test receipt was recorded. No network delivery was attempted.",
                  );
                }}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
              >
                <Send className="w-3.5 h-3.5" />
                Send Customer Test Event
              </button>
            </div>
            {portalTestReceipt && (
              <div
                role="status"
                className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 space-y-1 break-all"
              >
                <p className="text-indigo-300 font-semibold">
                  Last customer test · Simulated
                </p>
                <p>
                  {portalTestReceipt.eventType} · <DashboardDate value={portalTestReceipt.timestamp}/>
                </p>
                <p className="font-mono text-zinc-400">
                  {portalTestReceipt.receiver}
                </p>
                <p className="text-zinc-500">
                  {portalTestReceipt.id} — no network delivery
                </p>
              </div>
            )}

            <div>
              <label
                htmlFor="portal-merchant-url"
                className="text-zinc-400 block mb-1"
              >
                Merchant Receiving URL
              </label>
              <input
                id="portal-merchant-url"
                type="url"
                value={portalMerchantUrl}
                onChange={(e) => setPortalMerchantUrl(e.target.value)}
                className="w-full max-w-xl bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-200"
              />
            </div>

            <div>
              <span className="text-zinc-400 block mb-2">
                Customer Event Type Subscriptions (Click to toggle)
              </span>
              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2.5">
                {Object.entries(portalSubscribedEvents).map(
                  ([evtType, enabled]) => (
                    <button
                      key={evtType}
                      type="button"
                      onClick={() =>
                        setPortalSubscribedEvents((prev) => ({
                          ...prev,
                          [evtType]: !prev[evtType],
                        }))
                      }
                      className={`p-3 rounded-lg border text-left transition-colors cursor-pointer ${
                        enabled
                          ? "bg-indigo-500/12 border-indigo-500/40 text-zinc-100"
                          : "bg-[#09090b] border-zinc-800 text-zinc-400"
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-indigo-300">
                          {evtType}
                        </span>
                        <span className="text-[10px] font-mono">
                          {enabled ? "Subscribed" : "Off"}
                        </span>
                      </div>
                    </button>
                  ),
                )}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
