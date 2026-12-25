// Compose a request on the configured backend authority, never resolve a
// client-influenced endpoint as a URL. The relay routes validate resource
// identifiers and operations separately; this boundary also rejects
// ambiguous encodings, path normalization, and fragments.
export function backendControlURL(configuredOrigin: string, endpoint: string): URL {
  const target = new URL(configuredOrigin);
  const separator = endpoint.indexOf("?");
  const pathname = separator === -1 ? endpoint : endpoint.slice(0, separator);
  const search = separator === -1 ? "" : endpoint.slice(separator + 1);
  if (!/^\/control\/v2\/(?:[A-Za-z0-9_-]+\/)+$/.test(pathname) ||
      /[\u0000-\u0020\u007f#\\]/.test(endpoint)) {
    throw new Error("Unsupported backend endpoint");
  }
  target.pathname = pathname;
  target.search = search;
  target.hash = "";
  return target;
}
