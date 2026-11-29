export type InspectorOption = { value: string; label: string };

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function exactDestinationID(value: string): string | null {
  return value.length === 36 && uuid.test(value) ? value.toLowerCase() : null;
}

export function destinationFilterOptions(raw: unknown): {
  options: InspectorOption[];
  hint: string;
} {
  const fallback = { options: [], hint: "Destination suggestions are unavailable. Enter an exact destination UUID." };
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return fallback;
  const value = raw as Record<string, unknown>;
  if (!Array.isArray(value.results) || value.results.length > 50 ||
      typeof value.count !== "number" || !Number.isSafeInteger(value.count) ||
      value.count < value.results.length) return fallback;
  const options: InspectorOption[] = [];
  const seen = new Set<string>();
  for (const item of value.results) {
    if (!item || typeof item !== "object" || typeof item.id !== "string" ||
        !exactDestinationID(item.id) || typeof item.name !== "string" ||
        item.name.length > 120 || seen.has(item.id.toLowerCase())) return fallback;
    const id = item.id.toLowerCase();
    seen.add(id);
    options.push({ value: id, label: item.name });
  }
  return { options, hint: value.count > options.length
    ? "Showing the first 50 destinations. Enter an exact destination UUID to filter any destination in this project."
    : "Choose a destination or enter its exact UUID." };
}

export async function boundedInspectorJSON<T>(
  fetchResponse: (signal: AbortSignal) => Promise<Response>,
  timeoutMs = 3000,
): Promise<T | null> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const deadline = new Promise<null>(resolve => {
      timer = setTimeout(() => { resolve(null); controller.abort(); }, timeoutMs);
    });
    const read = Promise.resolve().then(() => fetchResponse(controller.signal))
      .then(async response => response.ok ? await response.json() as T : null)
      .catch(() => null);
    return await Promise.race([deadline, read]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}
