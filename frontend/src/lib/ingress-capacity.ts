export type IngressCapacity = { active: number; limit: number };

export function parseIngressCapacity(raw: unknown): IngressCapacity | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const { active, limit } = raw as Record<string, unknown>;
  if (typeof active !== "number" || typeof limit !== "number" ||
      !Number.isSafeInteger(active) || !Number.isSafeInteger(limit) ||
      active < 0 || limit < 0) return null;
  return { active, limit };
}

export function readIngressCapacity(payload: unknown): IngressCapacity | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload) || !("capacity" in payload)) return null;
  return parseIngressCapacity(payload.capacity);
}
