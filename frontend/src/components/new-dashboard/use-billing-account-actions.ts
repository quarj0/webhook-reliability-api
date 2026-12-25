/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
"use client";

import { useRef, useState } from "react";
import { FLEX_PACKS } from "@/lib/billing-catalog";
import { liveRequest } from "./live-dashboard-api";
import { accountPath } from "./use-live-account";

export function useBillingAccountActions({
  flexCreditsChoice,
  currentPlanId,
  flexPurchasedBalance,
  setCurrentPlanId,
  setFlexPurchasedBalance,
  setBillingRecords,
  triggerToast,
  authenticated,
  profileNameInput,
  setUserAccount,
  setTeamMembers,
  newEmailInput,
  setPreviewEmailChallenge,
  setNewEmailInput,
  setEmailVerifyCode,
  userAccount,
  previewEmailChallenge,
  emailVerifyCode,
  deleteAccountConfirmText,
  setShowDeleteAccountModal,
  projects,
  clearSources,
  clearEndpoints,
  clearConnections,
  clearIssues,
  clearEvents,
  clearApiKeys,
  clearTestPayload,
  clearTransformInput,
  clearTransformEnvelope,
  clearTransformTopic,
  clearPortalSubscriptions,
  clearPortalUrl,
  clearPortalTestReceipt,
  clearStreamActive,
  clearTestSource,
  clearTestEventType,
  clearTestStatus,
  clearTestDestination,
  clearAlertChannels,
  setProjects,
  setActiveProjectId,
  setSupportTickets,
  setAccountUsage,
  setMfaEnabled,
  setSsrfProtection,
  setPayloadRedaction,
  setWorkspace,
  setAccountDeletedScreen,
  liveAccount,
  liveInventory,
}) {
  const accountFlight = useRef(false);
  const [accountBusy, setAccountBusy] = useState("");

  async function runAccountMutation(action, work) {
    if (accountFlight.current) return;
    accountFlight.current = true;
    setAccountBusy(action);
    try {
      await work();
    } catch (error) {
      triggerToast("Account request failed", error.message || "Try again.");
    } finally {
      accountFlight.current = false;
      setAccountBusy("");
    }
  }

  const clearProjectConfiguration = (projectId) => {
    clearTestPayload(projectId);
    clearTransformInput(projectId);
    clearTransformEnvelope(projectId);
    clearTransformTopic(projectId);
    clearPortalSubscriptions(projectId);
    clearPortalUrl(projectId);
    clearPortalTestReceipt(projectId);
    clearStreamActive(projectId);
    clearTestSource(projectId);
    clearTestEventType(projectId);
    clearTestStatus(projectId);
    clearTestDestination(projectId);
    clearAlertChannels(projectId);
  };

  // ============================================================================
  // BILLING & FLEX CREDITS PURCHASE HANDLER (continuity-draft-3 packs)
  // ============================================================================
  const handlePurchaseFlexCredits = (e) => {
    e?.preventDefault();
    const pack =
      FLEX_PACKS.find((p) => p.credits === Number(flexCreditsChoice)) ?? FLEX_PACKS[0];

    const nextBalance =
      currentPlanId === "flex"
        ? flexPurchasedBalance + pack.credits
        : pack.credits;

    if (!Number.isSafeInteger(nextBalance)) {
      triggerToast(
        "Balance limit",
        "The preview balance cannot safely represent this purchase.",
      );
      return;
    }

    setCurrentPlanId("flex");
    setFlexPurchasedBalance(nextBalance);
    setBillingRecords((prev) => [
      {
        id: `bill_${crypto.randomUUID()}`,
        date: new Date().toISOString().split("T")[0],
        description: `Flex Prepaid Credit Pack (+${pack.credits.toLocaleString()} carry-forward credits)`,
        reference: `PREVIEW_FLEX_${crypto.randomUUID().slice(0, 8)}`,
        amount: `$${pack.priceUsd.toFixed(2)}`,
        status: "Active",
      },
      ...prev,
    ]);
    triggerToast(
      "Preview credits added",
      `Added ${pack.credits.toLocaleString()} carry-forward credits ($${pack.priceUsd.toFixed(2)}). Active balance: ${nextBalance.toLocaleString()} credits.`,
    );
  };

  // ============================================================================
  // ACCOUNT MANAGEMENT HANDLERS
  // ============================================================================
  const handleSaveProfileName = (e) => {
    e.preventDefault();
    if (authenticated) {
      if (!liveAccount.capabilities.profile || !profileNameInput.trim()) return;
      void runAccountMutation("profile", async () => {
        await liveRequest(accountPath, {
          method: "PATCH",
          body: JSON.stringify({ full_name: profileNameInput.trim() }),
        });
        liveAccount.refresh();
        liveInventory.refresh();
        triggerToast("Profile Updated", "Your display name has been updated.");
      });
      return;
    }
    if (!profileNameInput.trim()) return;
    const trimmed = profileNameInput.trim();
    setUserAccount((prev) => ({ ...prev, fullName: trimmed }));
    setTeamMembers((prev) =>
      prev.map((m) => (m.id === "mem_01" ? { ...m, name: trimmed } : m)),
    );
    triggerToast(
      "Profile Updated",
      "Your display name has been updated across your workspace.",
    );
  };

  const handleRequestEmailChange = (e) => {
    e.preventDefault();
    if (authenticated) return;
    const targetEmail = newEmailInput.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(targetEmail)) {
      triggerToast("Invalid Email", "Please enter a valid email address.");
      return;
    }
    if (targetEmail === userAccount.email.toLowerCase()) {
      triggerToast(
        "Same Email",
        "The new email matches your current primary email.",
      );
      return;
    }
    // Unauthenticated demonstration only. Never authenticate a real account locally.
    const sample = new Uint32Array(1);
    const ceiling = Math.floor(2 ** 32 / 900000) * 900000;
    do {
      crypto.getRandomValues(sample);
    } while (sample[0] >= ceiling);
    const code = String(100000 + (sample[0] % 900000));
    setPreviewEmailChallenge({
      email: targetEmail,
      code,
      expiresAt: Date.now() + 600000,
      attempts: 0,
    });
    setUserAccount((prev) => ({ ...prev, pendingEmail: targetEmail }));
    setNewEmailInput("");
    setEmailVerifyCode("");
    triggerToast(
      "Verification challenge created",
      `A local verification challenge was created for ${targetEmail}. No email was sent.`,
    );
  };

  const handleVerifyNewEmail = (e) => {
    e.preventDefault();
    if (authenticated) return;
    if (!userAccount.pendingEmail) return;
    const challenge = previewEmailChallenge;
    if (
      !challenge ||
      challenge.email !== userAccount.pendingEmail ||
      challenge.expiresAt <= Date.now() ||
      challenge.attempts >= 5
    ) {
      setPreviewEmailChallenge(null);
      setUserAccount((prev) => ({ ...prev, pendingEmail: "" }));
      setEmailVerifyCode("");
      triggerToast("Challenge expired", "Request a new verification code.");
      return;
    }
    if (emailVerifyCode.trim() !== challenge.code) {
      setPreviewEmailChallenge((prev) => ({
        ...prev,
        attempts: prev.attempts + 1,
      }));
      triggerToast("Invalid Code", "The verification code does not match.");
      return;
    }
    const confirmedEmail = userAccount.pendingEmail;
    setPreviewEmailChallenge(null);
    setUserAccount((prev) => ({
      ...prev,
      email: confirmedEmail,
      pendingEmail: "",
    }));
    setTeamMembers((prev) =>
      prev.map((m) =>
        m.id === "mem_01" ? { ...m, email: confirmedEmail } : m,
      ),
    );
    setEmailVerifyCode("");
    triggerToast(
      "Primary Email Updated",
      `Preview profile email updated to ${confirmedEmail}; no real account changed.`,
    );
  };

  const handleRevokeSession = (sessionId) => {
    if (authenticated) {
      if (
        !liveAccount.sessions?.some(
          (item) => item.id === sessionId && !item.current,
        )
      )
        return;
      void runAccountMutation("session", async () => {
        await liveRequest(accountPath, {
          method: "POST",
          body: JSON.stringify({ session_id: sessionId }),
        });
        liveAccount.refresh();
        triggerToast(
          "Session Revoked",
          "The selected login session has been signed out.",
        );
      });
      return;
    }
    setUserAccount((prev) => ({
      ...prev,
      activeSessions: prev.activeSessions.filter((s) => s.id !== sessionId),
    }));
    triggerToast(
      "Session Revoked",
      "Preview session removed; no real device was signed out.",
    );
  };

  const handleConfirmDeleteAccount = (e) => {
    e.preventDefault();
    if (authenticated) {
      if (
        !liveAccount.capabilities.deletion ||
        !liveAccount.user?.email ||
        deleteAccountConfirmText !== liveAccount.user.email
      )
        return;
      void runAccountMutation("delete", async () => {
        const response = await fetch("/api/account/deletion", {
          method: "DELETE",
          credentials: "same-origin",
          cache: "no-store",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            confirmation_email: deleteAccountConfirmText,
          }),
        });
        if (response.status !== 202) {
          const data = await response.json().catch(() => null);
          throw new Error(
            typeof data?.detail === "string"
              ? data.detail
              : "Account deletion was not accepted.",
          );
        }
        window.location.replace("/account/deletion/complete");
      });
      return;
    }
    if (deleteAccountConfirmText.trim() !== userAccount.email) {
      triggerToast(
        "Confirmation Mismatch",
        `Type "${userAccount.email}" exactly to confirm.`,
      );
      return;
    }
    setShowDeleteAccountModal(false);
    for (const project of projects) {
      clearSources(project.id);
      clearEndpoints(project.id);
      clearConnections(project.id);
      clearIssues(project.id);
      clearEvents(project.id);
      clearApiKeys(project.id);
      clearProjectConfiguration(project.id);
    }
    setProjects([]);
    setActiveProjectId("");
    setTeamMembers([]);
    setBillingRecords([]);
    setSupportTickets([]);
    setPreviewEmailChallenge(null);
    setCurrentPlanId("free");
    setFlexPurchasedBalance(0);
    setAccountUsage(0);
    setMfaEnabled(true);
    setSsrfProtection(true);
    setPayloadRedaction(true);
    setWorkspace({
      id: "preview_workspace",
      name: "Workspace",
      slug: "workspace",
      dataPlaneStatus: "Not connected",
      tenantIsolation: "Preview",
    });
    setUserAccount({
      id: "preview_account",
      fullName: "Preview account",
      email: "preview@example.invalid",
      pendingEmail: "",
      authProvider: "Not connected",
      createdAt: "—",
      activeSessions: [],
    });
    setAccountDeletedScreen(true);
  };

  return {
    handlePurchaseFlexCredits,
    handleSaveProfileName,
    handleRequestEmailChange,
    handleVerifyNewEmail,
    handleRevokeSession,
    handleConfirmDeleteAccount,
    accountBusy,
  };
}
