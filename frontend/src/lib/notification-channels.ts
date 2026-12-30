export const channelKinds = ["email", "webhook", "slack", "discord", "teams", "pagerduty"] as const;
export type ChannelKind = (typeof channelKinds)[number];
export type ChannelRow = {
  kind: ChannelKind;
  eligible: boolean;
  configured: boolean;
  failure?: boolean;
  recovery?: boolean;
  enabled: boolean;
};
export type ChannelSnapshot = { channels: ChannelRow[] };
export type ChannelCredentials = { url: string } | { url: string; secret: string } | { routing_key: string };

const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export function channelKind(value: unknown): ChannelKind | null {
  return channelKinds.find(kind => kind === value) ?? null;
}

export function parseChannels(value: unknown): ChannelSnapshot | null {
  if (!object(value) || !Array.isArray(value.channels) || value.channels.length !== channelKinds.length) return null;
  const found = new Map<ChannelKind, ChannelRow>();
  for (const row of value.channels) {
    if (!object(row)) return null;
    const kind = channelKind(row.kind);
    const { eligible, configured, enabled } = row;
    if (!kind || found.has(kind) || typeof eligible !== "boolean" || typeof configured !== "boolean" ||
        typeof enabled !== "boolean" || (enabled && !configured)) return null;
    const { failure, recovery } = row;
    if (failure === undefined && recovery === undefined) {
      found.set(kind, { kind, eligible, configured, enabled });
    } else if (typeof failure === "boolean" && typeof recovery === "boolean") {
      found.set(kind, { kind, eligible, configured, enabled, failure, recovery });
    } else return null;
  }
  return { channels: channelKinds.map(kind => found.get(kind)!) };
}

export function parseChannelSwitch(value: unknown): { enabled: boolean } | null {
  return object(value) && Object.keys(value).length === 1 && Object.hasOwn(value, "enabled") &&
    typeof value.enabled === "boolean" ? { enabled: value.enabled } : null;
}

export function parseMultiChannelCredentials(kind: ChannelKind, value: unknown): ChannelCredentials | null {
  if (!object(value) || kind === "email") return null;
  if (kind === "pagerduty") {
    return Object.keys(value).length === 1 && typeof value.routing_key === "string" &&
      /^[A-Za-z0-9]{32}$/.test(value.routing_key) ? { routing_key: value.routing_key } : null;
  }
  const url = value.url;
  if (typeof url !== "string" || url.length > 2048 || !/^https:\/\//i.test(url) || /[^\x21-\x7e]|\\/.test(url)) return null;
  try {
    const target = new URL(url);
    if (!target.hostname || target.username || target.password || target.port || target.hash ||
        (kind !== "teams" && target.search)) return null;
  } catch { return null; }
  if (kind === "webhook") {
    const secret = value.secret;
    return Object.keys(value).length === 2 && typeof secret === "string" &&
      /^[\x21-\x7e]{32,256}$/.test(secret) ? { url, secret } : null;
  }
  return Object.keys(value).length === 1 ? { url } : null;
}

/** A per-kind write can only confirm the row it changed, never siblings. */
export function mergeConfirmedChannel(
  previous: ChannelSnapshot, response: ChannelSnapshot, kind: ChannelKind,
): ChannelSnapshot {
  const confirmed = response.channels.find(row => row.kind === kind);
  if (!confirmed) return previous;
  return { channels: previous.channels.map(row => row.kind === kind ? confirmed : row) };
}

export function parseChannelUpdate(kind: ChannelKind, method: "PATCH" | "PUT", value: unknown) {
  if (!object(value)) return null;
  const {failure, recovery, ...rest} = value;
  if (method === "PATCH" && Object.keys(value).length === 1 && value.remove === true)
    return {remove: true};
  if (!("failure" in value || "recovery" in value))
    return method === "PATCH" ? parseChannelSwitch(value) : parseMultiChannelCredentials(kind, value);
  if (typeof failure !== "boolean" || typeof recovery !== "boolean") return null;
  if (method === "PATCH") return Object.keys(rest).length ? null : {failure, recovery};
  const credentials = parseMultiChannelCredentials(kind, rest);
  return credentials ? {...credentials, failure, recovery} : null;
}
