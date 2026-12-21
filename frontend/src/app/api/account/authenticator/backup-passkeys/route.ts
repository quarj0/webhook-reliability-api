import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import {
  backupPasskeyList, backupPasskeyOptions, recoveryHeaders, recoveryId, recoveryRecord, validCredential,
} from "@/lib/backup-passkey-response";

const root = "/control/v2/security/authenticator/backup-passkeys/";
const reply = (value: unknown, status = 200) => NextResponse.json(value, { status, headers: recoveryHeaders });
const failure = (status: number) => reply({detail:"Backup passkey operation could not be completed."},
  [400,401,403,404,409,429].includes(status) ? status : 503);
const factor = (value: unknown): value is string => typeof value === "string" && value.length >= 6 && value.length <= 32;

export async function GET() {
  const token = await sessionToken();
  if (!token) return failure(401);
  try {
    const response = await djangoFetch(root, {signal:AbortSignal.timeout(8000)}, token);
    if ([403,404].includes(response.status)) return reply({available:false,passkeys:[]});
    if (!response.ok) return failure(response.status);
    const data = backupPasskeyList(await readResponse(response));
    return data ? reply(data) : failure(502);
  } catch { return failure(503); }
}

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return failure(403);
  const token = await sessionToken();
  if (!token) return failure(401);
  const body: unknown = await request.json().catch(() => null);
  if (!recoveryRecord(body)) return failure(400);
  let path: string, payload: Record<string, unknown>;
  if (body.action === "start" && factor(body.code) && Object.keys(body).length === 2) {
    path = root + "start/"; payload = {code:body.code};
  } else if (body.action === "complete" && recoveryId(body.proof_id) && validCredential(body.credential)
      && Object.keys(body).length === 3) {
    path = root + "complete/"; payload = {proof_id:body.proof_id,credential:body.credential};
  } else if (body.action === "revoke" && recoveryId(body.id) && factor(body.code)
      && Object.keys(body).length === 3) {
    path = root + body.id + "/revoke/"; payload = {code:body.code};
  } else return failure(400);
  try {
    const response = await djangoFetch(path, {method:"POST",body:JSON.stringify(payload),signal:AbortSignal.timeout(8000)},token);
    if (!response.ok) return failure(response.status);
    const data = await readResponse(response);
    if (body.action === "start") {
      const options = backupPasskeyOptions(data);
      return options ? reply(options) : failure(502);
    }
    if (body.action === "complete" && recoveryRecord(data) && recoveryId(data.id))
      return reply({id:data.id}, 201);
    if (body.action === "revoke" && recoveryRecord(data) && data.revoked === true)
      return reply({revoked:true});
    return failure(502);
  } catch { return failure(503); }
}
