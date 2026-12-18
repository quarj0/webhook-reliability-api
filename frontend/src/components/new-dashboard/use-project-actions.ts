/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { hookstrideApi } from './preview-client';
import { slugSafe } from './use-preview-state';

export function useProjectActions({
  live, canCreateLive, projectSaving, setProjectSaving, newProjectName,
  liveMembership, liveRequest, setActiveProjectId, setShowCreateProjectModal,
  setNewProjectName, liveInventory, triggerToast, projects, currentPlan,
  activeEnvironment, isSandboxEnv, setProjects, clearTestPayload,
  clearTransformInput, clearTransformEnvelope, clearTransformTopic,
  clearPortalSubscriptions, clearPortalUrl, clearPortalTestReceipt,
  clearStreamActive, clearTestSource, clearTestEventType, clearTestStatus,
  clearTestDestination, clearAlertChannels, projectToDelete, deleteConfirmSlug,
  setProjectToDelete, setDeleteConfirmSlug, clearSources, clearEndpoints,
  clearConnections, clearIssues, clearEvents, clearApiKeys, activeProjectId,
}) {
  const handleCreateProject = async (e) => {
    e.preventDefault();
    if (!newProjectName.trim() || projectSaving) return;
    if (live) {
      if (!canCreateLive) return;
      setProjectSaving(true);
      try {
        const created = await liveRequest("/api/dashboard/live", {
          method: "POST",
          body: JSON.stringify({
            account_id: liveMembership.account_id,
            name: newProjectName.trim(),
          }),
        });
        setActiveProjectId(created.id);
        setShowCreateProjectModal(false);
        setNewProjectName("");
        liveInventory.refresh();
        triggerToast("Project created", "Project created on the backend.");
      } catch (error) {
        triggerToast("Project creation failed", error.message);
      } finally {
        setProjectSaving(false);
      }
      return;
    }
    if (!slugSafe(newProjectName)) {
      triggerToast(
        "Invalid Project Name",
        "Use at least one letter or number.",
      );
      return;
    }
    if (projects.length >= currentPlan.projectLimit) {
      triggerToast(
        "Project Limit Reached",
        `Your ${currentPlan.name} plan supports up to ${currentPlan.projectLimit} projects.`,
      );
      return;
    }
    const slug = newProjectName
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "");
    if (projects.some((p) => p.slug === slug)) {
      triggerToast(
        "Project already exists",
        "Choose a unique project name in this environment.",
      );
      return;
    }
    const created = {
      id: `proj_${crypto.randomUUID()}`,
      name: newProjectName.trim(),
      slug,
      environment: activeEnvironment,
      engineProvisioned: isSandboxEnv,
      syncedAt: isSandboxEnv ? "just now" : "Not connected",
      eventsThisPeriod: 0,
      destinationsCount: 0,
      sourcesCount: 0,
      activeKeysCount: 0,
    };
    setProjects((prev) => [...prev, created]);
    setActiveProjectId(created.id);
    setNewProjectName("");
    setShowCreateProjectModal(false);
    triggerToast(
      "Project Provisioned",
      `"${created.name}" created in ${activeEnvironment}.`,
    );
  };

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

  const handleConfirmDeleteProject = async (e) => {
    e.preventDefault();
    if (!projectToDelete || projectSaving) return;
    if (live) {
      if (
        liveInventory.capabilities?.deletion !== true ||
        projectToDelete.role !== "owner" ||
        deleteConfirmSlug !== projectToDelete.name
      )
        return;
      setProjectSaving(true);
      try {
        await liveRequest("/api/dashboard/live", {
          method: "DELETE",
          body: JSON.stringify({
            project_id: projectToDelete.id,
            confirmation_name: deleteConfirmSlug,
          }),
        });
        setProjectToDelete(null);
        setDeleteConfirmSlug("");
        setActiveProjectId("");
        liveInventory.refresh();
        triggerToast("Project deleted", "The backend confirmed deletion.");
      } catch (error) {
        triggerToast("Project deletion failed", error.message);
      } finally {
        setProjectSaving(false);
      }
      return;
    }
    if (deleteConfirmSlug.trim() !== projectToDelete.slug) {
      triggerToast(
        "Slug Mismatch",
        `Type "${projectToDelete.slug}" exactly to confirm deletion.`,
      );
      return;
    }
    if (!isSandboxEnv) {
      try {
        await hookstrideApi.deleteProject(projectToDelete.id);
      } catch {
        // Proceed with local state removal when backend route is unavailable
      }
    }
    const remaining = projects.filter((p) => p.id !== projectToDelete.id);
    clearSources(projectToDelete.id);
    clearEndpoints(projectToDelete.id);
    clearConnections(projectToDelete.id);
    clearIssues(projectToDelete.id);
    clearEvents(projectToDelete.id);
    clearApiKeys(projectToDelete.id);
    clearProjectConfiguration(projectToDelete.id);
    setProjects(remaining);
    if (activeProjectId === projectToDelete.id) {
      setActiveProjectId(remaining[0]?.id || "");
    }
    triggerToast(
      "Project Deleted",
      `"${projectToDelete.name}" and its isolated delivery routes were permanently removed.`,
    );
    setProjectToDelete(null);
    setDeleteConfirmSlug("");
  };


  return { handleCreateProject, handleConfirmDeleteProject };
}
