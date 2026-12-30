// The backend remains the authoritative PSL/DNS validator. Never send the local part.
export function companyDomain(value: string): string | null {
  if (value !== value.trim() || value.length > 253 || /[@/\\:*?#\[\]\s]/u.test(value) || value.endsWith(".")) return null;
  try {
    const host = new URL("https://" + value).hostname.toLowerCase();
    return /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(host)
      && host.length <= 253 && !/^\d+(?:\.\d+)+$/.test(host) ? host : null;
  } catch { return null; }
}

export function emailCompanyDomain(value: string): string | null {
  const parts = value.trim().split("@");
  return parts.length === 2 && parts[0] && !/\s/u.test(parts[0]) ? companyDomain(parts[1]) : null;
}
