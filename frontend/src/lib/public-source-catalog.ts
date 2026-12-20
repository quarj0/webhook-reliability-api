// Public metadata only. This contract deliberately carries no provisioning,
// authorization, or project availability flags.
export type PublicSource = {
  slug: string;
  display_name: string;
  category: string;
  scheme: string;
  signature_header: string;
  verified?: boolean;
};

export function parsePublicSourceCatalog(value: unknown): PublicSource[] | null {
  if (typeof value !== 'object' || !value || !('sources' in value) || !Array.isArray(value.sources)) return null;
  if (value.sources.length === 0 || value.sources.length > 2000) return null;
  const sources: PublicSource[] = [];
  const slugs = new Set<string>();
  for (const row of value.sources) {
    if (!row || typeof row !== 'object') return null;
    const { slug, display_name, category, scheme, signature_header, verified } = row;
    if (
      typeof slug !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,79}$/.test(slug) || slugs.has(slug) ||
      typeof display_name !== 'string' || !display_name.trim() || display_name.length > 120 ||
      typeof category !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(category) ||
      typeof scheme !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,79}$/.test(scheme) ||
      typeof signature_header !== 'string' || signature_header.length > 160 ||
      (verified !== undefined && typeof verified !== 'boolean')
    ) return null;
    slugs.add(slug);
    // Older backend deployments may still advertise the retired integration.
    if (slug === 'braintree') continue;
    sources.push({ slug, display_name: display_name.trim(), category, scheme, signature_header: signature_header.trim(), ...(verified === undefined ? {} : { verified }) });
  }
  return sources;
}
