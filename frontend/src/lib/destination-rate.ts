export function readRate(data: unknown, project: string, destination: string) {
  if (!data || typeof data !== "object") return null;
  const value = data as Record<string, unknown>;
  const { revision, requests_per_second: rate, pending } = value;
  if (value.project !== project || value.destination !== destination ||
      typeof pending !== "boolean" || typeof revision !== "string" ||
      !/^\d{4}-\d\d-\d\dT[\d:.]+(?:Z|\+00:00)$/.test(revision) ||
      !Number.isFinite(Date.parse(revision)) ||
      (rate !== null && (typeof rate !== "number" || !Number.isInteger(rate) || rate < 1 || rate > 200))) return null;
  return { project, destination, revision, pending, requests_per_second: rate };
}
