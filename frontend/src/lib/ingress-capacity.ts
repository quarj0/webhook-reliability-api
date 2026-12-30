export type IngressCapacity = { active: number; limit: number } |
  { active: number; limit: null; unlimited: true };

export function parseIngressCapacity(raw: unknown): IngressCapacity | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const { active, limit, unlimited } = raw as Record<string, unknown>;
  if (typeof active !== "number" || !Number.isSafeInteger(active) || active < 0) return null;
  if (limit === null && unlimited === true) return { active, limit, unlimited };
  if (typeof limit !== "number" || !Number.isSafeInteger(limit) || limit < 0 || unlimited === true) return null;
  return { active, limit };
}

export function readIngressCapacity(payload: unknown): IngressCapacity | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload) || !("capacity" in payload)) return null;
  return parseIngressCapacity(payload.capacity);
}
