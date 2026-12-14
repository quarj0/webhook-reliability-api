"use client";

import { useEffect, useState } from "react";
import { SupportNewProject } from "@/components/support-new-project";

type Project = {
  id: string;
  name: string;
  account_name: string;
  is_active: boolean;
};

export function SupportProjectPicker({
  onSelect,
  onBack,
  onGuardChange,
}: {
  onSelect: (projectId: string) => void;
  onBack: () => void;
  onGuardChange?: (locked: boolean) => void;
}) {
  const [creating, setCreating] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [signInRequired, setSignInRequired] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/support/projects", {
      cache: "no-store",
      signal: controller.signal,
    })
      .then(async (response) => {
        const payload = (await response.json()) as {
          projects?: Project[];
          detail?: string;
        };
        if (!response.ok) {
          if (response.status === 401) setSignInRequired(true);
          throw new Error(payload.detail || "Could not load your projects.");
        }
        setProjects(Array.isArray(payload.projects) ? payload.projects : []);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) {
          setError(
            reason instanceof Error
              ? reason.message
              : "Could not load projects.",
          );
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, []);

  if (creating)
    return (
      <SupportNewProject
        onGuardChange={onGuardChange}
        onCreated={(id) => {
          onSelect(id);
          window.location.assign("/dashboard/projects/" + id);
        }}
        onBack={() => setCreating(false)}
      />
    );

  return (
    <div className="hs-support-project-view">
      <button type="button" className="hs-support-back" onClick={onBack}>
        ← Back to chat
      </button>
      <h3>Choose a project</h3>
      <p>
        Support can only check the projects you're authorized to access.
        Selecting one starts a separate, project-scoped conversation.
      </p>
      {loading && <p role="status">Loading your projects…</p>}
      {error && <p role="alert">{error}</p>}
      {signInRequired && (
        <a className="hs-support-primary" href="/login">
          Sign in →
        </a>
      )}
      {!loading && !error && projects.length === 0 && (
        <p>
          No accessible projects yet. <a href="/dashboard">Go to dashboard →</a>
        </p>
      )}
      {!loading && !error && (
        <button
          type="button"
          className="hs-support-primary"
          onClick={() => setCreating(true)}
        >
          Create a project
        </button>
      )}
      {!loading &&
        !error &&
        projects.map((project) => (
          <button
            type="button"
            key={project.id}
            className="hs-support-project-choice"
            onClick={() => onSelect(project.id)}
          >
            <strong>{project.name}</strong>
            <span>
              {project.account_name} · {project.is_active ? "Active" : "Paused"}
            </span>
          </button>
        ))}
    </div>
  );
}
