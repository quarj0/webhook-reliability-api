import type { ApiKey } from "@/lib/types";

export function parseActiveApiKeyLimit(value: string | null): number | null {
  if (value === null || !/^(0|[1-9][0-9]*)$/.test(value)) return null;
  const limit = Number(value);
  return Number.isSafeInteger(limit) && limit >= 0 ? limit : null;
}

export function keyIsActive(key: ApiKey, now: number): boolean {
  return key.is_active && !key.revoked_at &&
    (key.expires_at === null || Date.parse(key.expires_at) > now);
}

export function keyCapacity(keys: ApiKey[], limit: number | null, now: number) {
  const active = keys.filter(key => keyIsActive(key, now)).length;
  return { active, remaining: limit === null ? null : Math.max(0, limit - active),
    atLimit: limit !== null && active >= limit };
}
