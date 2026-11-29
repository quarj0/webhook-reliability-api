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
