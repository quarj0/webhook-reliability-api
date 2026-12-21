export type AuthenticationMethod = "email_code" | "google" | "password" | "saml";

export type AccountProfile = {
  id: string | number;
  email: string;
  first_name: string;
  last_name: string;
  date_joined: string | null;
  authentication_method: AuthenticationMethod | null;
};

function primaryMethod(value: unknown): AuthenticationMethod | null {
  return value === "email_code" || value === "google" || value === "password" || value === "saml" ? value : null;
}

function joinedAt(value: unknown): string | null {
  // Only accept a timestamp from the account API, never infer signup from a
  // project, session, linked OAuth identity, or browser clock.
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return null;
  const instant = new Date(value);
  return Number.isNaN(instant.valueOf()) ? null : instant.toISOString();
}

export function accountProfile(value: unknown): AccountProfile | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const row = value as Record<string, unknown>;
  if (!(typeof row.id === "number" || typeof row.id === "string") ||
      typeof row.email !== "string" || typeof row.first_name !== "string" || typeof row.last_name !== "string") return null;
  return {
    id: row.id, email: row.email, first_name: row.first_name, last_name: row.last_name,
    date_joined: joinedAt(row.date_joined),
    authentication_method: primaryMethod(row.authentication_method),
  };
}

export function accountProfileDisplay(profile: AccountProfile | null) {
  const method = primaryMethod(profile?.authentication_method);
  const joined = joinedAt(profile?.date_joined);
  return {
    authProvider: !profile ? "—" : method === "email_code" ? "Email code" :
      method === "google" ? "Google OAuth" : method === "password" ? "Password" : method === "saml" ? "SAML SSO" : "Unknown",
    createdAt: joined?.slice(0, 10) ?? "—",
  };
}
