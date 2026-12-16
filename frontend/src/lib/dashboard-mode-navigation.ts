const routeByView = {
  overview: "",
  logs: "events",
  dlq: "issues",
  "test-studio": "test-studio",
  sources: "sources",
  destinations: "destinations",
  routing: "connections",
  portal: "customer-portal",
  analytics: "analytics",
  alerts: "alerts",
  support: "help",
  projects: "",
  "project-settings": "settings",
  workspace: "team",
  security: "settings",
  billing: "billing",
  account: "account",
} as const;
export type DashboardView = keyof typeof routeByView;
export type DashboardWorkspaceTab = "general" | "team";
const workspaceTab = (value: unknown): DashboardWorkspaceTab => value === "team" ? "team" : "general";
const uuid = /^[a-f\d-]{36}$/i;

function testView(value: unknown): DashboardView {
  return typeof value === "string" && Object.hasOwn(routeByView, value) ? value as DashboardView : "overview";
}

export function readModeNavigation(query: { view?: unknown; projectHint?: unknown; workspaceHint?: unknown; tab?: unknown }) {
  return {
    view: testView(query.view),
    workspaceTab: workspaceTab(query.tab),
    project: typeof query.projectHint === "string" && uuid.test(query.projectHint) ? query.projectHint : "",
    workspace: typeof query.workspaceHint === "string" && uuid.test(query.workspaceHint) ? query.workspaceHint : "",
  };
}

export function testModeHref(path: string, filters: URLSearchParams, project?: string, workspace?: string): string {
  let view: DashboardView = "overview";
  const suffix = /^\/dashboard\/projects\/[a-f\d-]{36}\/([^/]+)/i.exec(path)?.[1];
  const section = (suffix || filters.get("section")) ?? "";
  if (path === "/dashboard/help") view = "support";
  else if (path.startsWith("/dashboard/workspaces/")) view = "workspace";
  else if (path === "/dashboard/account") view = "account";
  else if (path === "/dashboard" && filters.get("view") === "projects") view = "projects";
  else if (section === "security") view = "security";
  else if (section === "settings" && filters.get("tab") === "keys") view = "security";
  else if (section === "incoming") view = "sources";
  else if (section) view = (Object.keys(routeByView) as DashboardView[]).find(key => routeByView[key] === section) ?? "overview";
  const query = new URLSearchParams();
  if (view !== "overview") query.set("view", view);
  if (view === "workspace" && workspaceTab(filters.get("tab")) === "team") query.set("tab", "team");
  if (project && uuid.test(project)) query.set("projectHint", project);
  if (workspace && uuid.test(workspace)) query.set("workspaceHint", workspace);
  return "/dashboard-test" + (query.size ? "?" + query : "");
}

export function liveModeHref(viewValue: unknown, hints?: { project: string; workspace: string; workspaceTab?: DashboardWorkspaceTab }): string {
  const view = testView(viewValue);
  const project = hints?.project && uuid.test(hints.project) ? hints.project : "";
  const workspace = hints?.workspace && uuid.test(hints.workspace) ? hints.workspace : "";
  const target = routeByView[view];
  if (view === "support") return "/dashboard/help" + (project ? "?project=" + encodeURIComponent(project) : "");
  if (view === "account") return "/dashboard/account" + (project ? "?project=" + encodeURIComponent(project) : "");
  if (view === "workspace" && workspace) {
    const query = new URLSearchParams();
    if (hints?.workspaceTab === "team") query.set("tab", "team");
    if (project) query.set("project", project);
    return `/dashboard/workspaces/${workspace}/settings` + (query.size ? "?" + query : "");
  }
  if (project && view !== "projects") {
    return `/dashboard/projects/${project}` + (target ? "/" + target : "") + (view === "security" ? "?tab=keys" : "");
  }
  const query = new URLSearchParams();
  if (workspace) query.set("workspace", workspace);
  if (view === "projects") query.set("view", "projects");
  else if (target && view !== "workspace") query.set("section", view === "security" ? "security" : target);
  return "/dashboard" + (query.size ? "?" + query : "");
}
