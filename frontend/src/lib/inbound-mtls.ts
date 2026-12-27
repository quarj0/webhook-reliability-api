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
export type InboundIssueInput = {name:string;expires_days:number} &
  ({certificate_pem:string;csr_pem?:never}|{csr_pem:string;certificate_pem?:never});
export type InboundIssue = {credential:InboundMTLSMetadata;token:string;runtime_available:false;certificate_pem?:string};
export function parseInboundIssue(value: unknown, managed: boolean): InboundIssue | null {
  if (!row(value) || value.runtime_available !== false || typeof value.token !== "string" || !/^whmtls_[a-f0-9]{64}$/.test(value.token)) return null;
  const credential = parseInboundCredential(value.credential);
  if (!credential || credential.masked_key !== value.token.slice(0,15)+"…"+value.token.slice(-4) || credential.revoked_at !== null) return null;
  if (managed) {
    if (Object.keys(value).sort().join(",")!=="certificate_pem,credential,runtime_available,token" ||
        typeof value.certificate_pem!=="string" || !publicPemBytes(value.certificate_pem,"CERTIFICATE",65536) ||
        Date.parse(credential.expires_at)-Date.parse(credential.created_at)>30*86400000 ||
        Date.parse(credential.certificate_expires_at)-Date.parse(credential.created_at)>30*86400000) return null;
    return {credential,token:value.token,runtime_available:false,certificate_pem:value.certificate_pem};
  }
  if ("certificate_pem" in value) return null;
  return {credential,token:value.token,runtime_available:false};
}

// Accept exactly a single bounded PEM block with canonical base64. Django
// verifies CSR proof of possession, policy and certificate cryptography.
export function publicPemBytes(pem: string,label:"CERTIFICATE"|"CERTIFICATE REQUEST",limit:number):Uint8Array<ArrayBuffer>|null {
  if(typeof pem!=="string"||pem.length>limit||/PRIVATE KEY/i.test(pem))return null;
  const match=pem.trim().match(new RegExp("^-----BEGIN "+label+"-----\r?\n([A-Za-z0-9+/=\r\n]+)\r?\n-----END "+label+"-----$"));
  if(!match)return null;
  const base64=match[1].replace(/\r?\n/g,"");
  if(!base64.length||base64.length%4!==0||!/^[A-Za-z0-9+/]+={0,2}$/.test(base64))return null;
  try{
    const raw=atob(base64);
    if(btoa(raw)!==base64)return null;
    return Uint8Array.from(raw,char=>char.charCodeAt(0));
  }catch{return null;}
}
export function publicCsrOnly(pem:string){return publicPemBytes(pem,"CERTIFICATE REQUEST",16384)!==null;}
export async function certificateMatchesReceipt(issue:InboundIssue):Promise<boolean>{
  if(!issue.certificate_pem)return true;
  const bytes=publicPemBytes(issue.certificate_pem,"CERTIFICATE",65536);
  if(!bytes)return false;
  const digest=new Uint8Array(await crypto.subtle.digest("SHA-256",bytes));
  return Array.from(digest,byte=>byte.toString(16).padStart(2,"0")).join("")===issue.credential.certificate_fingerprint;
}

// Only the public leaf may leave the browser. Django validates the certificate.
export function publicLeafOnly(pem: string) {
  const text = pem.trim();
  return text.startsWith("-----BEGIN CERTIFICATE-----") && text.endsWith("-----END CERTIFICATE-----")
    && text.split("-----BEGIN").length === 2 && text.split("-----END").length === 2
    && !/PRIVATE KEY/i.test(text);
}
