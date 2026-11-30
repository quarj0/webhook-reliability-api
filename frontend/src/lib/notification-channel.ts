export const channelKinds = ["email", "slack", "webhook"] as const;
export type ChannelKind = typeof channelKinds[number];
export type ChannelState = { available: ChannelKind[]; selected: ChannelKind; configured: boolean; active: boolean };
export type ChannelInput = {kind: "email"} | {kind: "slack"; url: string} | {kind: "webhook"; url: string; secret: string};
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const kind = (v: unknown): v is ChannelKind => typeof v === "string" && channelKinds.includes(v as ChannelKind);
export function parseChannelState(v: unknown): ChannelState | null {
  if (!object(v) || !Array.isArray(v.available) || !v.available.every(kind) ||
      !v.available.includes("email") || new Set(v.available).size !== v.available.length ||
      !kind(v.selected) || typeof v.configured !== "boolean" || typeof v.active !== "boolean" ||
      v.configured !== (v.selected !== "email") || (v.selected === "email" && !v.active) ||
      (v.active && !v.available.includes(v.selected))) return null;
  return {available: v.available, selected: v.selected, configured: v.configured, active: v.active};
}
export function parseChannelInput(v: unknown): ChannelInput | null {
  if (!object(v)) return null;
  if (v.kind === "email" && Object.keys(v).length === 1) return {kind:"email"};
  if (v.kind !== "slack" && v.kind !== "webhook") return null;
  if (typeof v.url !== "string" || v.url.length > 2048 || /[^\x21-\x7e]|\\/.test(v.url)) return null;
  try {
    const url = new URL(v.url);
    if (url.protocol !== "https:" || !url.hostname || url.username || url.password ||
        (url.port && url.port !== "443") || url.search || url.hash) return null;
    if (v.kind === "slack") {
      if (Object.keys(v).length !== 2 || !/^https:\/\/hooks\.slack\.com\/services\/[A-Za-z0-9]+\/[A-Za-z0-9]+\/[A-Za-z0-9]+$/.test(v.url)) return null;
      return {kind:"slack",url:v.url};
    }
    if (Object.keys(v).length !== 3 || typeof v.secret !== "string" ||
        !/^[\x21-\x7e]{32,256}$/.test(v.secret)) return null;
    return {kind:"webhook",url:v.url,secret:v.secret};
  } catch { return null; }
}
