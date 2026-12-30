// Only canonical, local links emitted by the notification service may survive login.
export function alertLink(path?: string | null): Record<string,string> | null {
  if (!path || path.length > 180) return null;
  const id = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}";
  const match = new RegExp(`^/dashboard/projects/(${id})/(?:alerts|events/(${id})|destinations/(${id})/health)$`).exec(path);
  if (!match) return null;
  const [, project, event, destination] = match;
  const scope = { mode:"production", alert_project:project };
  if (event) return {...scope, section:"logs", alert_event:event};
  if (destination) return {...scope, section:"destinations", alert_destination:destination};
  return {...scope, section:"alerts"};
}
