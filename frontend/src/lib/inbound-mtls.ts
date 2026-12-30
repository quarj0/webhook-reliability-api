const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const fingerprint = /^[a-f0-9]{64}$/;
const masked = /^whmtls_[a-f0-9]{8}…[a-f0-9]{4}$/;
const date = (value: unknown): value is string => typeof value === "string" && Number.isFinite(Date.parse(value));
const row = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
export const validMTLSId = (value: unknown): value is string => typeof value === "string" && uuid.test(value);
export type InboundMTLSMetadata = {
  id: string; name: string; masked_key: string; certificate_fingerprint: string;
  certificate_expires_at: string; expires_at: string; revoked_at: string | null; created_at: string;
};
export type InboundMTLSStatus = {
  project_id: string; environment: "production"; entitled: boolean; runtime_available: false;
  credentials: InboundMTLSMetadata[];
};
export function parseInboundCredential(value: unknown): InboundMTLSMetadata | null {
  if (!row(value) || !validMTLSId(value.id) || typeof value.name !== "string" || !value.name || value.name.length > 100 ||
      typeof value.masked_key !== "string" || !masked.test(value.masked_key) ||
      typeof value.certificate_fingerprint !== "string" || !fingerprint.test(value.certificate_fingerprint) ||
      !date(value.certificate_expires_at) || !date(value.expires_at) || !date(value.created_at) ||
      value.revoked_at !== null && !date(value.revoked_at) ||
      Date.parse(value.expires_at) > Date.parse(value.certificate_expires_at) ||
      Date.parse(value.expires_at) <= Date.parse(value.created_at)) return null;
  return {id:value.id,name:value.name,masked_key:value.masked_key,certificate_fingerprint:value.certificate_fingerprint,
    certificate_expires_at:value.certificate_expires_at,expires_at:value.expires_at,revoked_at:value.revoked_at,created_at:value.created_at};
}
export function parseInboundMTLS(value: unknown, project: string): InboundMTLSStatus | null {
  if (!row(value) || value.project_id !== project || value.environment !== "production" ||
      typeof value.entitled !== "boolean" || value.runtime_available !== false ||
      !Array.isArray(value.credentials) || value.credentials.length > 100) return null;
  const credentials = value.credentials.map(parseInboundCredential);
  if (credentials.some(c => !c) || new Set(credentials.map(c => c?.id)).size !== credentials.length) return null;
  return {project_id:project, environment:"production",entitled:value.entitled,runtime_available:false,
    credentials:credentials as InboundMTLSMetadata[]};
}
export function parseInboundIssue(value: unknown): { credential: InboundMTLSMetadata; token: string; runtime_available: false } | null {
  if (!row(value) || value.runtime_available !== false || typeof value.token !== "string" || !/^whmtls_[a-f0-9]{64}$/.test(value.token)) return null;
  const credential = parseInboundCredential(value.credential);
  if (!credential || credential.masked_key !== value.token.slice(0,15)+"…"+value.token.slice(-4) || credential.revoked_at !== null) return null;
  return {credential,token:value.token,runtime_available:false};
}

// Only the public leaf may leave the browser. Django validates the certificate.
export function publicLeafOnly(pem: string) {
  const text = pem.trim();
  return text.startsWith("-----BEGIN CERTIFICATE-----") && text.endsWith("-----END CERTIFICATE-----")
    && text.split("-----BEGIN").length === 2 && text.split("-----END").length === 2
    && !/PRIVATE KEY/i.test(text);
}

export function parseInboundReadiness(value: unknown) {
  if (!row(value) || typeof value.edge_attested !== "boolean" ||
      typeof value.project_projected !== "boolean" || value.funded_delivery_verified !== false ||
      !Array.isArray(value.credentials) || value.credentials.length > 100) return null;
  const credentials: {id:string; projected:boolean}[] = [];
  for (const item of value.credentials) {
    if (!row(item) || !validMTLSId(item.id) || typeof item.projected !== "boolean" ||
        credentials.some(c => c.id === item.id)) return null;
    credentials.push({id:item.id, projected:item.projected});
  }
  if (!value.edge_attested && (value.project_projected || credentials.length)) return null;
  return {edge_attested:value.edge_attested, project_projected:value.project_projected,
    funded_delivery_verified:false, credentials};
}
