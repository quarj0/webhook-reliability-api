// Project IDs and filter values can originate in server responses or the
// browser address bar. Encode independently at the path/query boundaries;
// the only navigation target is the same-origin export endpoint.
export function activityExportHref(
  projectId: string,
  filters: Record<string, string>,
  format: "csv" | "json",
): string | undefined {
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) return undefined;
  const entries = Object.entries({ ...filters, export_type: format });
  const query = entries
    .map(([key, value]) => encodeURIComponent(key) + "=" + encodeURIComponent(value))
    .join("&");
  return "/api/projects/" + encodeURIComponent(projectId) + "/events/export?" + query;
}
