"use client";

import toast from "react-hot-toast";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

import { FormEvent, useRef, useState } from "react";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

export type ManagementCredential = {
  id: string;
  name: string;
  masked_token: string;
  status: "active" | "revoked" | "expired";
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  revoked_at: string | null;
};

function date(value: string | null): string {
  return value
    ? new Date(value).toLocaleString("en-GB", {
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "Never";
}

export function ManagementTokenManager({
  initialTokens,
  hasMore,
  nextPage,
  legacyMode,
}: {
  initialTokens: ManagementCredential[];
  hasMore: boolean;
  nextPage: number | null;
  legacyMode: boolean;
}) {
  const [tokens, setTokens] = useState(initialTokens);
  const [more, setMore] = useState(hasMore);
  const [page, setPage] = useState(nextPage);
  const [label, setLabel] = useState("");
  const [days, setDays] = useState("30");
  const [issued, setIssued] = useState("");
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const pending = useRef(false);

  async function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || issued || unknown) return;
    pending.current = true;
    setBusy(true);

    setIssued("");
    try {
      const response = await boundedBackendRead(signal => fetch("/api/control/security/management-token", {
        signal,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          label: label.trim(),
          expires_days: Number(days),
        }),
      }), r => r.json(), 10000);
      const body = response?.data as {
        detail?: string;
        token?: string;
        credential?: ManagementCredential;
      };
      if (!response?.ok || typeof body?.token !== "string" || !body.token) {
        if (response && [400, 401, 403, 404, 429].includes(response.status)) { toast.error("Could not generate the management token."); return; }
        throw new Error("unconfirmed");
      }
      setIssued(body.token);
      if (body.credential) {
        setTokens((current) => [body.credential!, ...current]);
      }
      setLabel("");
      toast.success(
        body.credential
          ? "Token created. Store its secret now; it will not be shown again."
          : "Token issued by the older backend. Save it now; history and naming will become available after the backend upgrade.",
      );
    } catch {
      setUnknown(true);
      toast.error("Token creation could not be confirmed. Reload token history before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function revoke(token: ManagementCredential) {
    if (pending.current || issued || unknown || token.status !== "active") return;
    if (
      !window.confirm(
        "Revoke " +
          token.name +
          "? Applications using this token will immediately lose access.",
      )
    )
      return;
    pending.current = true;
    setBusy(true);

    try {
      const response = await fetch(
        "/api/control/security/management-tokens/" + token.id + "/revoke",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        },
      );
      const body = (await response.json()) as {
        detail?: string;
        credential?: ManagementCredential;
      };
      if (!response.ok || !body.credential) {
        throw new Error(body.detail || "Could not revoke the token.");
      }
      setTokens((current) =>
        current.map((item) => (item.id === token.id ? body.credential! : item)),
      );
      toast.success(
        "Token revoked. Existing integrations using it must be updated.",
      );
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function loadOlder() {
    if (pending.current || issued || unknown || !page) return;
    pending.current = true;
    setBusy(true);

    try {
      const response = await fetch(
        "/api/control/security/management-tokens?page=" +
          page +
          "&page_size=50",
        { cache: "no-store" },
      );
      const body = (await response.json()) as {
        detail?: string;
        tokens?: ManagementCredential[];
        has_more?: boolean;
        next_page?: number | null;
      };
      if (!response.ok || !Array.isArray(body.tokens)) {
        throw new Error(
          body.detail || "Could not load older management tokens.",
        );
      }
      setTokens((current) => {
        const known = new Set(current.map((token) => token.id));
        return [
          ...current,
          ...body.tokens!.filter((token) => !known.has(token.id)),
        ];
      });
      setMore(Boolean(body.has_more));
      setPage(body.next_page ?? null);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <div className="workspace-panels management-token-manager">
      {legacyMode && (
        <p className="workspace-note" role="status">
          Token history is temporarily unavailable while the development backend
          is upgrading. You can still generate a token and copy it once.
        </p>
      )}
      {unknown && <p role="alert">Token creation unconfirmed. Reload token history before retrying. <button type="button" className="workspace-back" onClick={() => window.location.reload()}>Reload tokens</button></p>}
      {issued && (
        <OneTimeSecretModal
          secret={issued}
          title="Save your Control API token"
          description="This token is shown only once. Only its masked identifier will be available later."
          copyLabel="Copy token"
          onDone={() => setIssued("")}
        />
      )}
      <section
        className="workspace-card management-token-create-card"
        aria-labelledby="issue-token-heading"
      >
        <div className="workspace-card-head">
          <div>
            <h2 id="issue-token-heading">Generate a management token</h2>
            <p>
              Name the integration so you can identify and revoke its credential
              later.
            </p>
          </div>
        </div>
        <p className="workspace-note">
          These tokens can manage resources across the account, not just one app
          or destination. The name is a label, not an access restriction. For
          event delivery, prefer a project-scoped API key.
        </p>
        <form
          onSubmit={(event) => void issue(event)}
          className="management-token-create-form"
        >
          <label className="management-token-field">
            <span className="management-token-field-label">App or purpose</span>
            <input
              className="management-token-input"
              type="text"
              maxLength={80}
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              placeholder="e.g. GitHub Actions QA"
              required
            />
          </label>
          <label className="block">
            <span className="block mb-2">Expiry</span>
            <select
              className="workspace-input"
              value={days}
              onChange={(event) => setDays(event.target.value)}
            >
              <option value="7">7 days</option>
              <option value="30">30 days</option>
              <option value="90">90 days</option>
              <option value="365">1 year</option>
            </select>
          </label>
          <div className="workspace-actions management-token-create-actions">
            <button className="workspace-button" type="submit" disabled={busy || unknown || Boolean(issued)}>
              {busy ? "Generating…" : "Generate token →"}
            </button>
          </div>
        </form>
      </section>
      <section
        className="workspace-card management-token-history"
        aria-labelledby="token-history-heading"
      >
        <div className="workspace-card-head">
          <div>
            <h2 id="token-history-heading">Previously generated tokens</h2>
            <p>
              Identifiers and usage history only. The original token value
              cannot be recovered.
            </p>
          </div>
          <span className="workspace-badge">{tokens.length} shown</span>
        </div>
        {tokens.length ? (
          <div
            className="workspace-scroll management-token-scroll"
            tabIndex={0}
            role="region"
            aria-label="Management token history"
          >
            <table className="workspace-table management-token-table">
              <thead>
                <tr>
                  <th scope="col">App / purpose</th>
                  <th scope="col">Identifier</th>
                  <th scope="col">Created</th>
                  <th scope="col">Last used</th>
                  <th scope="col">Expires</th>
                  <th scope="col">Status</th>
                  <th scope="col">Action</th>
                </tr>
              </thead>
              <tbody>
                {tokens.map((token) => (
                  <tr key={token.id}>
                    <td
                      data-label="App / purpose"
                      className="management-token-name"
                    >
                      <strong>{token.name}</strong>
                    </td>
                    <td
                      data-label="Identifier"
                      className="management-token-identifier"
                    >
                      <code>{token.masked_token}</code>
                    </td>
                    <td data-label="Created">{date(token.created_at)}</td>
                    <td data-label="Last used">{date(token.last_used_at)}</td>
                    <td data-label="Expires">{date(token.expires_at)}</td>
                    <td
                      data-label="Status"
                      className="management-token-status-cell"
                    >
                      <span
                        className={
                          "management-token-status management-token-status-" +
                          token.status
                        }
                      >
                        {token.status}
                      </span>
                    </td>
                    <td data-label="Action" className="management-token-action">
                      {token.status === "active" ? (
                        <button
                          type="button"
                          className="workspace-button workspace-button-alt management-token-revoke"
                          disabled={busy || unknown || Boolean(issued)}
                          onClick={() => void revoke(token)}
                        >
                          Revoke
                        </button>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="workspace-empty">
            No management tokens have been generated yet.
          </p>
        )}
        {more && page && (
          <div className="workspace-actions">
            <button
              type="button"
              className="workspace-button workspace-button-alt"
              disabled={busy || unknown || Boolean(issued)}
              onClick={() => void loadOlder()}
            >
              {busy ? "Loading…" : "Load older tokens"}
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
