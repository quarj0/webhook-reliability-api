export async function accountSecurityRequest<T>(path: string, body?: object, signal?: AbortSignal) {
  const response = await fetch(path, {
    ...(body ? { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } } : {}),
    credentials: "same-origin",
    cache: "no-store",
    signal,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || data === null) {
    const detail = [data?.detail, Array.isArray(data?.email) ? data.email[0] : null, Array.isArray(data?.code) ? data.code[0] : null].find(text => typeof text === "string");
    throw new Error(detail || "Account security is temporarily unavailable.");
  }
  return data as T;
}
