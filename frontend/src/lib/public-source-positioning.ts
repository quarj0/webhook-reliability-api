import catalog from "@/data/public-provider-catalog.json";

// This is a catalog count, not a promise of project-specific provisioning.
export const publicSourceCatalogLabel =
  catalog.length >= 100 ? "100+ webhook sources" : "webhook sources";
