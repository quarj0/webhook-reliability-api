export type DestinationAutoReplay = {
  id: string;
  auto_replay_available: boolean;
  auto_replay_enabled: boolean;
};
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
export const destinationReplayId = (value: string): boolean =>
  /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);

export function parseDestinationAutoReplay(value: unknown, destinationId: string): DestinationAutoReplay | null {
  if (!object(value) || !destinationReplayId(destinationId) || typeof value.id !== "string" ||
      value.id.toLowerCase() !== destinationId.toLowerCase() ||
      typeof value.auto_replay_available !== "boolean" || typeof value.auto_replay_enabled !== "boolean") return null;
  return {
    id: destinationId,
    auto_replay_available: value.auto_replay_available,
    auto_replay_enabled: value.auto_replay_enabled,
  };
}

export function parseAutoReplayPatch(value: unknown): { auto_replay_enabled: boolean } | null {
  if (!object(value) || Object.keys(value).length !== 1 || !Object.hasOwn(value, "auto_replay_enabled") ||
      typeof value.auto_replay_enabled !== "boolean") return null;
  return { auto_replay_enabled: value.auto_replay_enabled };
}
