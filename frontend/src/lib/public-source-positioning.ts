import catalog from "@/data/public-provider-catalog.json";

// The catalog includes provider, standard and custom source definitions.
export const publicSourcePositioningHeadline = catalog.length >= 100
  ? "Receive and route webhooks from 100+ sources"
  : "Receive and route webhooks from your sources";
