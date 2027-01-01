// Share data loading and permission checks with the owning dashboard section.
export const productionSections = {
  connections: { owner: "routing", title: "Connections" },
  replays: { owner: "dlq", title: "Replays" },
  polling: { owner: "destinations", title: "Polling Streams" },
  mtls: { owner: "destinations", title: "mTLS" },
} as const;

export function productionSection(id: string) {
  return Object.hasOwn(productionSections, id)
    ? productionSections[id as keyof typeof productionSections]
    : undefined;
}
