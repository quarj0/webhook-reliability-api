"use client";

import { useState, type FormEvent } from "react";
import type { Snapshot } from "@/components/support-project-actions";

const choices = [
  ["project.configure", "Update project name or slug"],
  ["event.test", "Send a signed test event"],
  ["event.replay", "Replay a completed event"],
  ["destination.delivery", "Change delivery payload format"],
  ["binding.create", "Register a routing reference"],
  ["team.invite", "Invite a workspace member"],
  ["team.member", "Change a member role or remove access"],
  ["team.resend", "Resend an invitation"],
  ["team.revoke", "Revoke an invitation"],
  ["alerts.update", "Enable or disable failure alerts"],
  ["alerts.test", "Send a failure-alert test"],
] as const;
type Action = (typeof choices)[number][0];

export function SupportUserActions({
  projectId,
  snapshot,
  onComplete,
  onGuardChange,
}: {
  projectId: string;
  snapshot: Snapshot;
  onComplete: () => Promise<void>;
  onGuardChange?: (locked: boolean) => void;
}) {
  const available = choices.filter(([value]) =>
    snapshot.available_actions?.includes(value),
  );
  const [action, setAction] = useState<Action | "">("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [review, setReview] = useState<{
    id: string;
    payload: Record<string, unknown>;
    details: Record<string, unknown>;
  } | null>(null);
  if (!available.length) return null;

  function field(name: string, value: string) {
    const contract =
      action === "destination.delivery" && name === "destination_id"
        ? snapshot.contracts?.find((item) => item.destination_id === value)
        : null;
    setValues((current) => ({
      ...current,
      [name]: value,
      ...(action === "destination.delivery" && name === "destination_id"
        ? {
            payload_format: contract?.payload_format || "envelope",
            field_map: JSON.stringify(contract?.field_map || {}, null, 2),
          }
        : {}),
    }));
    setReview(null);
    setError("");
    setDone("");
  }
  function select(
    name: string,
    label: string,
    items: { value: string; label: string }[],
    required = true,
  ) {
    return (
      <label>
        {label}
        <select
          aria-label={label}
          required={required}
          value={values[name] || ""}
          onChange={(e) => field(name, e.target.value)}
        >
          <option value="">Choose…</option>
          {items.map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </select>
      </label>
    );
  }
  function payload(): Record<string, unknown> {
    if (action === "project.configure")
      return {
        name: values.name ?? snapshot.project.name,
        slug: values.slug ?? snapshot.project.slug,
        expected_name: snapshot.project.name,
        expected_slug: snapshot.project.slug,
      };
    if (action === "event.test")
      return { destination_id: values.destination_id };
    if (action === "event.replay") return { event_id: values.event_id };
    if (action === "binding.create")
      return {
        source: values.source,
        endpoint: values.destination_id,
        reference: values.reference,
      };
    if (action === "destination.delivery") {
      const current = snapshot.contracts?.find(
        (c) => c.destination_id === values.destination_id,
      );
      return {
        destination_id: values.destination_id,
        payload_format: values.payload_format,
        field_map:
          values.payload_format === "mapped"
            ? JSON.parse(values.field_map || "{}")
            : {},
        expected_payload_format: current?.payload_format || "envelope",
        expected_field_map: current?.field_map || {},
      };
    }
    if (action === "team.invite")
      return { email: values.email, role: values.role };
    if (action === "team.member") {
      const member = snapshot.team?.members.find(
        (item) => item.id === values.member_id,
      );
      return {
        member_id: values.member_id,
        action: values.member_action,
        expected_role: member?.role,
        ...(values.member_action === "role" ? { role: values.role } : {}),
      };
    }
    if (action === "team.resend" || action === "team.revoke") {
      const invitation = snapshot.team?.invitations.find(
        (item) => item.id === values.invite_id,
      );
      return {
        invite_id: values.invite_id,
        expected_email: invitation?.email,
        expected_role: invitation?.role,
      };
    }
    if (action === "alerts.update")
      return {
        enabled: values.enabled === "true",
        expected_enabled: snapshot.alerts?.enabled ?? false,
      };
    return {};
  }
  async function preview(event: FormEvent) {
    event.preventDefault();
    if (!action) return;
    setBusy(true);
    setError("");
    setDone("");
    setReview(null);
    try {
      const body = payload();
      const response = await fetch("/api/support/project-actions/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, action, payload: body }),
      });
      const data = await response.json();
      if (!response.ok)
        throw new Error(
          typeof data.detail === "string"
            ? data.detail
            : "Could not preview this action. Refresh and check your permissions and fields.",
        );
      setReview({ id: data.approval_id, payload: body, details: data.preview });
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not preview action.",
      );
    } finally {
      setBusy(false);
    }
  }
  async function confirm() {
    if (!review || !action) return;
    setBusy(true);
    setError("");
    onGuardChange?.(true);
    try {
      const response = await fetch("/api/support/project-actions/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: projectId,
          action,
          payload: review.payload,
          approval_id: review.id,
        }),
      });
      const data = await response.json();
      if (!response.ok)
        throw new Error(
          typeof data.detail === "string"
            ? data.detail
            : "Could not confirm the action outcome. Refresh activity or settings before trying again.",
        );
      setReview(null);
      setValues({});
      setAction("");
      setDone(
        action.startsWith("event.")
          ? "Event accepted for delivery. Check Activity for the result."
          : "Action completed.",
      );
      await onComplete();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Action failed.");
    } finally {
      setBusy(false);
      onGuardChange?.(false);
    }
  }
  const destinations = snapshot.destinations
    .filter((d) => d.is_active)
    .map((d) => ({ value: d.id, label: d.name }));
  const roles = [
    "viewer",
    "contributor",
    "developer",
    ...(snapshot.role === "owner" ? ["admin"] : []),
  ].map((r) => ({ value: r, label: r }));
  return (
    <section
      className="hs-support-project-health"
      aria-label="More confirmed actions"
    >
      <h4>More project actions</h4>
      <p>
        Only actions allowed by your workspace role are offered. Keys and
        billing stay read-only.
      </p>
      <form className="hs-support-destination-form" onSubmit={preview}>
        <fieldset
          disabled={busy}
          style={{ border: 0, padding: 0, minWidth: 0 }}
        >
          <label>
            Action
            <select
              aria-label="Action"
              value={action}
              onChange={(e) => {
                setAction(e.target.value as Action | "");
                setValues({});
                setReview(null);
                setError("");
                setDone("");
              }}
            >
              <option value="">Choose an action…</option>
              {available.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {action === "project.configure" && (
            <>
              <label>
                Project name
                <input
                  value={values.name ?? snapshot.project.name}
                  maxLength={120}
                  onChange={(e) => field("name", e.target.value)}
                />
              </label>
              <label>
                Project slug
                <input
                  value={values.slug ?? snapshot.project.slug}
                  maxLength={80}
                  onChange={(e) => field("slug", e.target.value)}
                />
              </label>
            </>
          )}
          {(action === "event.test" ||
            action === "destination.delivery" ||
            action === "binding.create") &&
            select("destination_id", "Destination", destinations)}
          {action === "event.test" && (
            <p>
              This sends one synthetic event using the destination's existing
              signing credentials and uses one event unit.
            </p>
          )}
          {action === "event.replay" && (
            <>
              {select(
                "event_id",
                "Recent completed event (optional)",
                snapshot.activity
                  .filter((e) => ["delivered", "failed"].includes(e.status))
                  .map((e) => ({
                    value: e.id,
                    label: e.id + " · " + e.status,
                  })),
                false,
              )}
              <label>
                Event ID to replay
                <input
                  required
                  maxLength={36}
                  pattern="[0-9a-fA-F-]{36}"
                  value={values.event_id || ""}
                  onChange={(e) => field("event_id", e.target.value)}
                />
              </label>
              <p>
                Replay uses one event unit and sends the stored event again.
                Your receiver must handle duplicates.
              </p>
            </>
          )}
          {action === "destination.delivery" && (
            <>
              {select(
                "payload_format",
                "Payload format",
                ["envelope", "raw", "mapped"].map((value) => ({
                  value,
                  label: value,
                })),
              )}
              {values.payload_format === "mapped" && (
                <label>
                  Field mapping (JSON)
                  <textarea
                    required
                    maxLength={4096}
                    value={values.field_map || ""}
                    onChange={(e) => field("field_map", e.target.value)}
                    placeholder={'{"type":"event.type"}'}
                  />
                </label>
              )}
              <p>Authentication mode and existing credentials are preserved.</p>
            </>
          )}
          {action === "binding.create" && (
            <>
              {select(
                "source",
                "Reference-routing connection",
                snapshot.sources
                  .filter((s) => s.routing === "reference")
                  .map((s) => ({ value: s.id, label: s.name })),
              )}
              <label>
                Reference
                <input
                  required
                  maxLength={255}
                  value={values.reference || ""}
                  onChange={(e) => field("reference", e.target.value)}
                />
              </label>
            </>
          )}
          {action === "team.invite" && (
            <>
              <label>
                Member email
                <input
                  type="email"
                  required
                  maxLength={150}
                  value={values.email || ""}
                  onChange={(e) => field("email", e.target.value)}
                />
              </label>
              {select("role", "Workspace role", roles)}
            </>
          )}
          {action === "team.member" && (
            <>
              {select(
                "member_id",
                "Workspace member",
                (snapshot.team?.members || [])
                  .filter(
                    (m) =>
                      m.role !== "owner" &&
                      (snapshot.role === "owner" || m.role !== "admin"),
                  )
                  .map((m) => ({
                    value: m.id,
                    label: m.email + " · " + m.role,
                  })),
              )}
              {select("member_action", "Membership change", [
                { value: "role", label: "Change role" },
                { value: "remove", label: "Remove workspace access" },
              ])}
              {values.member_action === "role" &&
                select("role", "New workspace role", roles)}
            </>
          )}
          {(action === "team.resend" || action === "team.revoke") &&
            select(
              "invite_id",
              "Pending invitation",
              (snapshot.team?.invitations || []).map((i) => ({
                value: i.id,
                label: i.email + " · " + i.role,
              })),
            )}
          {action === "alerts.update" &&
            select("enabled", "Failure alerts", [
              { value: "true", label: "Enabled" },
              { value: "false", label: "Disabled" },
            ])}
          {action === "alerts.test" && (
            <p>
              A test email is queued for the verified workspace owner, subject
              to the existing hourly limit.
            </p>
          )}
          {action && (
            <button className="hs-support-primary" type="submit">
              {busy ? "Working…" : "Review this action"}
            </button>
          )}
        </fieldset>
      </form>
      {review && (
        <div className="hs-support-destination-review">
          <h4>Review before confirming</h4>
          <dl>
            {Object.entries(review.details).map(([key, value]) => (
              <div key={key}>
                <dt>{key.replaceAll("_", " ")}</dt>
                <dd>
                  {typeof value === "object"
                    ? JSON.stringify(value)
                    : String(value)}
                </dd>
              </div>
            ))}
          </dl>
          <button
            className="hs-support-primary"
            type="button"
            disabled={busy}
            onClick={() => void confirm()}
          >
            Confirm this action
          </button>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {done && <p role="status">{done}</p>}
    </section>
  );
}
