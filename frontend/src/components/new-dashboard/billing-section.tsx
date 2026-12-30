/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
"use client";
import { DashboardDate } from "../dashboard-date";

import { useState } from "react";
import { Check, Clock, CreditCard, ShieldAlert } from "lucide-react";
import {
  CAPABILITY_FLAGS,
  FLEX_PACKS,
  estimateTeamMonthlyUsd,
} from "@/lib/billing-catalog";
import { PLAN_TIERS } from "./dashboard-preview-data";
import { StatusPill } from "./ui-primitives";

export function BillingSection({
  currentPlanId,
  flexPurchasedBalance,
  heldBufferCount = 0,
  expiredBufferCount = 0,
  selectedFlexPackId,
  setSelectedFlexPackId,
  handlePurchaseFlexCredits,
  setCurrentPlanId,
  triggerToast,
  live,
  billingRecords,
}) {
  const [confirmPurchase, setConfirmPurchase] = useState(false);

  const activePack =
    FLEX_PACKS.find((p) => p.id === selectedFlexPackId) ?? FLEX_PACKS[0];
  const teamEstimate = estimateTeamMonthlyUsd(250_000);

  return (
    <div className="space-y-6">
      {CAPABILITY_FLAGS.checkoutUsesAuthorizedCatalogOnly && (
        <div className="rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-3 text-xs text-indigo-200 flex items-center justify-between gap-3">
          <span>
            Catalog preview:{" "}
            <code className="font-mono">{CAPABILITY_FLAGS.catalogVersion}</code>
            . Live checkout remains gated to the authorized catalog until
            cutover.
          </span>
          <span className="font-mono text-[10px] uppercase shrink-0">
            Advisory
          </span>
        </div>
      )}

      {/* Credit Balance & 24-Hour Exhaustion Buffer Summary */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90">
          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
            Active Flex Balance
          </span>
          <span className="mt-1 block font-mono text-xl font-bold text-emerald-400">
            {Number(flexPurchasedBalance ?? 0).toLocaleString()} credits
          </span>
          <span className="mt-0.5 block text-[11px] text-zinc-500">
            Consumed after Team period allowance
          </span>
        </div>

        <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90">
          <span className="text-[10px] font-mono uppercase text-zinc-500 flex items-center gap-1.5">
            <Clock className="w-3 h-3 text-amber-400" />
            24h Held (202)
          </span>
          <span className="mt-1 block font-mono text-xl font-bold text-amber-300">
            {Number(heldBufferCount ?? 0).toLocaleString()}
          </span>
          <span className="mt-0.5 block text-[11px] text-zinc-500">
            Resume automatically on top-up
          </span>
        </div>

        <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90">
          <span className="text-[10px] font-mono uppercase text-zinc-500 block items-center gap-1.5">
            <ShieldAlert className="w-3 h-3 text-zinc-400" />
            24h Expired Holds
          </span>
          <span className="mt-1 block font-mono text-xl font-bold text-zinc-200">
            {Number(expiredBufferCount ?? 0).toLocaleString()}
          </span>
          <span className="mt-0.5 block text-[11px] text-zinc-500">
            Not delivered and not charged
          </span>
        </div>
      </div>

      {/* 4-Tier Plan Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        {PLAN_TIERS.map((plan) => {
          const isCurrent = plan.id === currentPlanId;
          const isFlex = plan.id === "flex";
          const isCustom = plan.id === "custom";
          const displayPrice =
            plan.id === "team" ? `$${teamEstimate.totalUsd}` : plan.price;

          return (
            <div
              key={plan.id}
              className={`p-5 rounded-xl bg-[#111113] border flex flex-col justify-between space-y-4 ${
                isCurrent ? "border-indigo-500/60" : "border-zinc-800/90"
              }`}
            >
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-zinc-100">
                    {plan.name}
                  </span>
                  {isCurrent && (
                    <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 text-[10px] font-mono">
                      {isFlex
                        ? `Active • ${Number(flexPurchasedBalance ?? 0).toLocaleString()} cr`
                        : "Current Plan"}
                    </span>
                  )}
                </div>
                <div className="flex items-baseline gap-1">
                  <span className="text-2xl font-bold font-mono text-zinc-100">
                    {isFlex ? `$${activePack.priceUsd}` : displayPrice}
                  </span>
                  <span className="text-xs text-zinc-500">
                    {isFlex
                      ? `for ${(activePack.credits / 1000).toLocaleString()}k credits`
                      : plan.period}
                  </span>
                </div>
                <p className="text-xs font-mono text-emerald-400">
                  {isFlex
                    ? `${activePack.credits.toLocaleString()} carry-forward credits`
                    : plan.allowanceLabel}
                </p>
                <ul className="space-y-1.5 pt-2 text-xs text-zinc-400">
                  {plan.features.map((f) => (
                    <li key={f} className="flex items-start gap-2">
                      <Check className="w-3.5 h-3.5 text-indigo-400 shrink-0 mt-0.5" />
                      <span>{f}</span>
                    </li>
                  ))}
                </ul>
              </div>

              {isFlex ? (
                <button
                  type="button"
                  onClick={() => {
                    setConfirmPurchase(true);
                    document
                      .getElementById("flex-pack-builder")
                      ?.scrollIntoView({ behavior: "smooth" });
                  }}
                  className="w-full py-2 rounded-lg text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white cursor-pointer"
                >
                  Select Flex Pack (${activePack.priceUsd})
                </button>
              ) : isCustom ? (
                <button
                  type="button"
                  onClick={() =>
                    triggerToast(
                      "Custom Quote Requested",
                      "Billing support will follow up with contract limits starting from $100/mo.",
                    )
                  }
                  className="w-full py-2 rounded-lg text-xs font-medium border border-zinc-700 bg-zinc-900 hover:bg-zinc-800 text-zinc-100 cursor-pointer"
                >
                  Request Custom Quote
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    setCurrentPlanId(plan.id);
                    triggerToast(
                      "Plan Updated",
                      `Switched workspace subscription to ${plan.name} (${plan.allowanceLabel}).`,
                    );
                  }}
                  disabled={isCurrent}
                  className={`w-full py-2 rounded-lg text-xs font-medium ${
                    isCurrent
                      ? "bg-zinc-900 text-zinc-500 border border-zinc-800 cursor-default"
                      : "bg-indigo-600 hover:bg-indigo-500 text-white cursor-pointer"
                  }`}
                >
                  {isCurrent ? "Active Subscription" : `Switch to ${plan.name}`}
                </button>
              )}
            </div>
          );
        })}
      </div>

      {/* Flex Prepaid Pack Configurator with Explicit Confirmation */}
      <form
        id="flex-pack-builder"
        onSubmit={(e) => {
          e.preventDefault();
          if (!confirmPurchase) {
            setConfirmPurchase(true);
            return;
          }
          handlePurchaseFlexCredits(e);
          setConfirmPurchase(false);
        }}
        className="p-5 rounded-xl bg-[#111113] border border-indigo-500/30 space-y-4 text-xs"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-mono text-[10px] uppercase">
                Flex Credit Packs
              </span>
              <h3 className="text-sm font-semibold text-zinc-100">
                Purchase Prepaid Credit Pack
              </h3>
            </div>
            <p className="text-zinc-400 mt-1">
              {live ? "" : "Local billing preview — no payment is collected."}
            </p>
            <p className="text-zinc-400 mt-1">
              1 credit per started 64 KiB uncompressed (max 256 KiB). Automatic
              retries and recovery replays use no extra credits.
            </p>
          </div>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
          {FLEX_PACKS.map((pack) => {
            const selected = pack.id === activePack.id;
            return (
              <button
                key={pack.id}
                type="button"
                onClick={() => {
                  setSelectedFlexPackId?.(pack.id);
                  setConfirmPurchase(false);
                }}
                className={`p-3 rounded-lg border text-left cursor-pointer transition-colors ${
                  selected
                    ? "border-indigo-500/60 bg-indigo-600/20 text-indigo-200"
                    : "bg-[#09090b] text-zinc-400 border-zinc-800 hover:text-zinc-200"
                }`}
              >
                <div className="font-mono text-sm font-semibold text-zinc-100">
                  {(pack.credits / 1000).toLocaleString()}k cr
                </div>
                <div className="font-mono text-xs text-indigo-300 mt-0.5">
                  ${pack.priceUsd} USD
                </div>
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-4 pt-2 border-t border-zinc-800/80">
          <label className="flex items-center gap-2 text-zinc-300 cursor-pointer">
            <input
              type="checkbox"
              checked={confirmPurchase}
              onChange={(e) => setConfirmPurchase(e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-900 accent-indigo-600"
            />
            <span>
              Confirm purchase of{" "}
              <strong>{activePack.credits.toLocaleString()}</strong>{" "}
              carry-forward credits for{" "}
              <strong>${activePack.priceUsd} USD</strong>
            </span>
          </label>

          <button
            type="submit"
            disabled={!confirmPurchase}
            className="py-2.5 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium flex items-center gap-2 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <CreditCard className="w-3.5 h-3.5" />
            <span>
              Purchase {activePack.credits.toLocaleString()} Credits • $
              {activePack.priceUsd}
            </span>
          </button>
        </div>
      </form>

      {/* Payment History */}
      <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
        <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold text-zinc-100">
              Prepaid &amp; Subscription Payment History
            </h3>
            <p className="text-xs text-zinc-400 mt-0.5">
              Prepaid and fixed-period billing with 24-hour hold buffers and
              zero surprise overages
            </p>
          </div>
        </div>
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
              <th className="py-2.5 px-4">Date</th>
              <th className="py-2.5 px-4">Description</th>
              <th className="py-2.5 px-4">Reference</th>
              <th className="py-2.5 px-4">Amount</th>
              <th className="py-2.5 px-4 text-right">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-800/70 text-xs">
            {billingRecords.length === 0 && (
              <tr>
                <td colSpan={5} className="py-10 text-center text-zinc-500">
                  No payment history yet.
                </td>
              </tr>
            )}
            {billingRecords.map((rec) => (
              <tr key={rec.id}>
                <td className="py-3 px-4 font-mono text-zinc-400">
                  <DashboardDate value={rec.date}/>
                </td>
                <td className="py-3 px-4 text-zinc-200">{rec.description}</td>
                <td className="py-3 px-4 font-mono text-[11px] text-zinc-500">
                  {rec.reference}
                </td>
                <td className="py-3 px-4 font-mono text-zinc-100">
                  {rec.amount}
                </td>
                <td className="py-3 px-4 text-right">
                  <StatusPill status={rec.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
