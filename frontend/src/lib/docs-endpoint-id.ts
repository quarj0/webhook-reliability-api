export function toEndpointId(method: string, path: string): string {
  return (
    "endpoint-" +
    method.toLowerCase() +
    "-" +
    path
      .replace(/[^a-z0-9]+/gi, "-")
      .replace(/^-|-$/g, "")
      .toLowerCase()
  );
}
