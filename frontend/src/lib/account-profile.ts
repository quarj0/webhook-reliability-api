export type AuthenticationMethod = "email_code" | "google" | "password" | "saml";

export type AccountProfile = {
  id: string | null;
  public_id: string | null;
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

const publicUuid = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i;

// The internal numeric Django user PK is retained on the legacy Control API
// only. Never copy it into a customer-visible BFF response, even on older API builds.
export function isPublicAccountId(candidate: unknown): candidate is string {
  return typeof candidate === "string" && publicUuid.test(candidate);
}

export function publicAccountId(value: unknown): string | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const candidate = (value as Record<string, unknown>).public_id;
  return isPublicAccountId(candidate) ? candidate.toLowerCase() : null;
}

export function publicAccountSummary(value: unknown) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const row = value as Record<string, unknown>;
  if (typeof row.email !== "string") return null;
  const id = publicAccountId(row);
  return {
    id, public_id: id, email: row.email,
    first_name: typeof row.first_name === "string" ? row.first_name : "",
    last_name: typeof row.last_name === "string" ? row.last_name : "",
    ...("date_joined" in row ? { date_joined: joinedAt(row.date_joined) } : {}),
    ...("authentication_method" in row ? { authentication_method: primaryMethod(row.authentication_method) } : {}),
  };
}

export function accountProfile(value: unknown): AccountProfile | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const row = value as Record<string, unknown>;
  if (!(typeof row.id === "number" || typeof row.id === "string" || publicAccountId(row)) ||
      typeof row.email !== "string" || typeof row.first_name !== "string" || typeof row.last_name !== "string") return null;
  return {
    id: publicAccountId(row), public_id: publicAccountId(row),
    email: row.email, first_name: row.first_name, last_name: row.last_name,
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
