/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useRef, useState } from 'react';

export function useResourceActions({
  live, liveResources, activeProjectId, activeScopeRef, scope, liveRequest,
  canDestination, mutateDestination, triggerToast, newSourceName, newSourceProvider,
  setNewSourceName, setShowAddSourceModal, setSourcePage, setSources,
  setConnections, setEndpoints, setResourceEdit, setResourceDelete,
  resourceDelete, setLiveSecrets, setRevealedSecrets, isSandboxEnv, sources,
}) {
  const handleCreateSource = (e) => {
    e.preventDefault();
    if (live) return;
    if (!newSourceName.trim()) return;
    const verifications = {
      Stripe: "Stripe-Signature (Raw HMAC-SHA256)",
      Paystack: "x-paystack-signature (HMAC-SHA512)",
      GitHub: "X-Hub-Signature-256",
      Shopify: "X-Shopify-Hmac-Sha256",
      Resend: "svix-signature (HMAC-SHA256)",
      "Custom HMAC": "X-HookStride-Signature (HMAC-SHA256)",
    };
    const slug = newSourceName
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_");
    const id = `src_${slug}_${crypto.randomUUID()}`;
    const created = {
      id,
      name: newSourceName.trim(),
      provider: newSourceProvider,
      ingestUrl: `https://in.hookstride.example/src/${id}`,
      verification: verifications[newSourceProvider] || "HMAC-SHA256",
      deduplication: true,
      accepted24h: 0,
      connectedDestinations: 0,
      status: "Active",
    };
    setSources((prev) => [created, ...prev]);
    setNewSourceName("");
    setShowAddSourceModal(false);
    setSourcePage(1);
    triggerToast(
      "Inbound Source Created",
      `Dedicated ingestion URL provisioned for "${created.name}".`,
    );
  };

  const [liveSourceBusy, setLiveSourceBusy] = useState(false);
  const sourceWriteRef = useRef(false);
  const canRenameSource =
    !live ||
    (!liveSourceBusy &&
      !liveResources.loading &&
      liveResources.sourceCapabilities?.renameSource === true);
  async function renameLiveSource(id, name) {
    if (!live || sourceWriteRef.current || !activeProjectId || !canRenameSource)
      throw Error("Operation unavailable.");
    sourceWriteRef.current = true;
    setLiveSourceBusy(true);
    try {
      const result = await liveRequest("/api/dashboard/live", {
        method: "POST",
        body: JSON.stringify({
          ingress_action: "rename_source",
          project_id: activeProjectId,
          source_id: id,
          name,
        }),
      });
      if (result?.id !== id || result?.name !== name)
        throw Error("Invalid source response. Refresh before retrying.");
      if (activeScopeRef.current !== scope)
        throw Error(
          "Project selection changed. The backend accepted the operation.",
        );
      liveResources.refresh();
    } finally {
      sourceWriteRef.current = false;
      setLiveSourceBusy(false);
    }
  }

  const saveResourceEdit = async (kind, id, values) => {
    const name = values.name.trim();
    if (!name) return;
    if (live) {
      if (kind === "source") {
        if (!canRenameSource) return;
        try {
          await renameLiveSource(id, name);
          setResourceEdit(null);
          triggerToast("Configuration saved", "Source updated.");
        } catch (e) {
          triggerToast("Update failed", e.message);
        }
        return;
      }
      if (kind !== "destination" || !canDestination("edit")) return;
      try {
        await mutateDestination("edit", {
          destination_id: id,
          name,
          url: values.url.trim(),
        });
        setResourceEdit(null);
        triggerToast("Configuration saved", "Destination updated.");
      } catch (e) {
        triggerToast("Update failed", e.message);
      }
      return;
    }
    if (kind === "source") {
      setSources((prev) =>
        prev.map((item) =>
          item.id === id
            ? { ...item, name, deduplication: values.deduplication }
            : item,
        ),
      );
      setConnections((prev) =>
        prev.map((c) => (c.sourceId === id ? { ...c, sourceName: name } : c)),
      );
    } else {
      setEndpoints((prev) =>
        prev.map((item) =>
          item.id === id ? { ...item, name, url: values.url.trim() } : item,
        ),
      );
      setConnections((prev) =>
        prev.map((c) =>
          c.destinationId === id ? { ...c, destinationName: name } : c,
        ),
      );
    }
    setResourceEdit(null);
    triggerToast(
      "Configuration saved",
      "Changes apply to this project and environment only.",
    );
  };

  const confirmResourceDeletion = async () => {
    if (!resourceDelete) return;
    const { kind, item } = resourceDelete;
    if (live) {
      if (kind !== "destination" || !canDestination("remove")) return;
      try {
        await mutateDestination("delete", {
          destination_id: item.id,
          confirmation_name: item.name,
        });
        setResourceDelete(null);
        setLiveSecrets((prev) => {
          const next = { ...prev[activeProjectId] };
          delete next[item.id];
          return { ...prev, [activeProjectId]: next };
        });
        triggerToast("Configuration deleted", "Destination deleted.");
      } catch (e) {
        triggerToast("Deletion failed", e.message);
      }
      return;
    }
    if (kind === "source") {
      setSources((prev) => prev.filter((src) => src.id !== item.id));
      setConnections((prev) => prev.filter((c) => c.sourceId !== item.id));
    } else {
      setEndpoints((prev) => prev.filter((ep) => ep.id !== item.id));
      setConnections((prev) => prev.filter((c) => c.destinationId !== item.id));
      setRevealedSecrets((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
    }
    setResourceDelete(null);
    triggerToast(
      "Configuration deleted",
      "Connected routes were removed. Historical delivery records are retained.",
    );
  };

  const handlePopulateScaleSources = () => {
    if (!isSandboxEnv) return;
    const generatedIds = new Set(
      sources
        .filter((src) => src.generatedPreview === true)
        .map((src) => src.id),
    );
    if (generatedIds.size) {
      setSources((prev) => prev.filter((src) => !generatedIds.has(src.id)));
      setConnections((prev) =>
        prev.filter((c) => !generatedIds.has(c.sourceId)),
      );
      setSourcePage(1);
      triggerToast(
        "Sample Sources Removed",
        "Your configured sources and their connections were preserved.",
      );
      return;
    }
    const providers = [
      { provider: "Stripe", ver: "Stripe-Signature (Raw HMAC-SHA256)" },
      { provider: "Shopify", ver: "X-Shopify-Hmac-Sha256" },
      { provider: "GitHub", ver: "X-Hub-Signature-256" },
      { provider: "Paystack", ver: "x-paystack-signature (HMAC-SHA512)" },
      { provider: "Resend", ver: "svix-signature (HMAC-SHA256)" },
      { provider: "Custom HMAC", ver: "X-HookStride-Signature (HMAC-SHA256)" },
    ];
    const tenants = [
      "EU Merchant",
      "NG Checkout",
      "US Enterprise",
      "UK Storefront",
      "APAC Partner",
      "Mobile SDK",
      "ERP Sync",
      "Partner Portal",
    ];
    const generated = Array.from({ length: 104 }, (_, idx) => {
      const p = providers[idx % providers.length];
      const t = tenants[idx % tenants.length];
      const num = String(idx + 5).padStart(3, "0");
      const id = `src_demo_${crypto.randomUUID()}`;
      return {
        id,
        name: `${p.provider} — ${t} #${num}`,
        provider: p.provider,
        ingestUrl: `https://in.hookstride.example/src/${id}`,
        verification: p.ver,
        deduplication: true,
        accepted24h: Math.floor(400 + Math.random() * 28000),
        connectedDestinations: 0,
        generatedPreview: true,
        status: idx % 19 === 0 ? "Paused" : "Active",
      };
    });
    setSources((prev) => [...prev, ...generated]);
    setSourcePage(1);
    triggerToast(
      "104 Sample Sources Added",
      "Simulated 100+ multi-provider sources with instant search, provider pills, and pagination.",
    );
  };


  return {
    liveSourceBusy, canRenameSource, handleCreateSource,
    saveResourceEdit, confirmResourceDeletion, handlePopulateScaleSources,
  };
}
