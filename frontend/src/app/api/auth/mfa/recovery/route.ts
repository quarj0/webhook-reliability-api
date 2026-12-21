import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { MFA_COOKIE, pendingMfaProof, SESSION_COOKIE, validRequestOrigin } from "@/lib/session";
import {
  backupPasskeyOptions, recoveryHeaders, recoveryId, recoveryRecord, replacementCodes,
  replacementFactor, validCredential,
} from "@/lib/backup-passkey-response";

const root = "/control/v2/auth/mfa/recovery/";
const reply = (value: unknown, status = 200) => NextResponse.json(value, { status, headers: recoveryHeaders });
const failure = (status: number) => reply({detail:"Backup passkey recovery could not be verified."},
  [400,401,403,404,409,429].includes(status) ? status : 503);

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return failure(403);
  const pending = await pendingMfaProof();
  if (!pending || pending.enrollmentRequired) return failure(401);
  const body: unknown = await request.json().catch(() => null);
  if (!recoveryRecord(body)) return failure(400);
  // The existing primary sign-in proof comes exclusively from the sealed HttpOnly cookie.
  let path: string, payload: Record<string, unknown> = {challenge:pending.challenge};
  if ((body.action === "status" || body.action === "start") && Object.keys(body).length === 1) {
    path = root + "passkey/" + body.action + "/";
  } else if (body.action === "verify" && recoveryId(body.proof_id) &&
      validCredential(body.credential) && Object.keys(body).length === 3) {
    path = root + "passkey/verify/";
    payload = {...payload,proof_id:body.proof_id,credential:body.credential};
  } else if (body.action === "reenroll" && recoveryId(body.proof_id) &&
      typeof body.code === "string" && /^\d{6}$/.test(body.code) && Object.keys(body).length === 3) {
    path = root + "reenroll/";
    payload = {...payload,proof_id:body.proof_id,code:body.code};
  } else return failure(400);
  try {
    const response = await djangoFetch(path,{method:"POST",body:JSON.stringify(payload),signal:AbortSignal.timeout(8000)});
    if (body.action === "status" && [403,404].includes(response.status)) return reply({available:false});
    if (!response.ok) return failure(response.status);
    const data = await readResponse(response);
    if (body.action === "status" && recoveryRecord(data) && typeof data.available === "boolean")
      return reply({available:data.available});
    if (body.action === "start") {
      const options = backupPasskeyOptions(data);
      return options ? reply(options) : failure(502);
    }
    if (body.action === "verify") {
      const factor = replacementFactor(data);
      return factor ? reply(factor) : failure(502);
    }
    const codes = replacementCodes(data);
    if (body.action !== "reenroll" || !codes) return failure(502);
    // Recovery does not issue or preserve any dashboard credential.
    const result = reply(codes);
    result.cookies.set(MFA_COOKIE,"",{path:"/",maxAge:0});
    result.cookies.set(SESSION_COOKIE,"",{path:"/",maxAge:0});
    return result;
  } catch { return failure(503); }
}
