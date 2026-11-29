export type DeliveryContract = {
  payload_format: string;
  field_map: Record<string, unknown>;
  auth_mode: string;
  credential_configured: boolean;
};

export function parseDeliveryContract(value: unknown, destinationId: string): DeliveryContract | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (v.endpoint !== destinationId || typeof v.payload_format !== "string" ||
      !["envelope", "raw", "mapped"].includes(v.payload_format) ||
      typeof v.auth_mode !== "string" || !["signed", "bearer", "api_key"].includes(v.auth_mode) ||
      typeof v.credential_configured !== "boolean" || !v.field_map ||
      typeof v.field_map !== "object" || Array.isArray(v.field_map)) return null;
  return { payload_format: v.payload_format, auth_mode: v.auth_mode,
    field_map: v.field_map as Record<string, unknown>, credential_configured: v.credential_configured };
}

export function needsReceiverCredential(mode: string, savedMode: string, configured: boolean): boolean {
  return mode !== "signed" && (mode !== savedMode || !configured);
}

export function mappingMatches(saved: Record<string, unknown>, requested: Record<string, unknown>): boolean {
  const a = Object.keys(saved).sort();
  const b = Object.keys(requested).sort();
  if (a.length !== b.length || a.some((key, index) => key !== b[index])) return false;
  return a.every(key => {
    const left = saved[key], right = requested[key];
    if (left === right) return true;
    if (!left || !right || typeof left !== "object" || typeof right !== "object" ||
        Array.isArray(left) || Array.isArray(right)) return false;
    const l = left as Record<string, unknown>, r = right as Record<string, unknown>;
    return Object.keys(l).length === 1 && Object.keys(r).length === 1 &&
      Object.hasOwn(l, "const") && Object.hasOwn(r, "const") &&
      (l.const === null || ["string", "number", "boolean"].includes(typeof l.const)) &&
      l.const === r.const;
  });
}
