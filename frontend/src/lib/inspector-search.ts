/** Shared bounds for the URL, live Inspector, and filtered export. */
export function inspectorFilterValueAllowed(key: string, value: string): boolean {
  const maximum = key === "idempotency_key" ? 255 : key === "q" ? 120 : 160;
  return !value.includes("\u0000") && [...value].length <= maximum;
}
