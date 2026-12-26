export const changelogCategories = [
  "New", "Improvement", "Fix", "Documentation", "Billing", "Security",
] as const;

export type ChangelogCategory = (typeof changelogCategories)[number];

export type ChangelogEntry = {
  id: string;
  date: string;
  category: ChangelogCategory;
  title: string;
  summary: string;
  highlights: readonly string[];
  links: readonly { label: string; href: string }[];
};

export const developmentSiteOrigin = "https://hookstride-dev.quarjoba.workers.dev";

function validateEntries(entries: readonly ({
  category: string;
} & Omit<ChangelogEntry, "category">)[]): ChangelogEntry[] {
  const ids = new Set<string>();
  let previousDate = "";
  return entries.map(entry => {
    const date = new Date(entry.date + "T00:00:00.000Z");
    if (
      !/^\d{4}-\d{2}-\d{2}$/.test(entry.date) ||
      Number.isNaN(date.getTime()) ||
      date.toISOString().slice(0, 10) !== entry.date ||
      (previousDate && entry.date > previousDate)
    ) {
      throw new Error("Changelog dates must be valid ISO dates, in newest-first order");
    }
    previousDate = entry.date;
    if (
      !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(entry.id) ||
      !entry.id.startsWith(entry.date + "-") ||
      ids.has(entry.id) ||
      !entry.title.trim() ||
      !entry.summary.trim() ||
      !entry.highlights.length ||
      entry.highlights.some(highlight => !highlight.trim()) ||
      !entry.links.length
    ) {
      throw new Error("Changelog entries require unique date-prefixed IDs and complete copy");
    }
    ids.add(entry.id);
    const category = changelogCategories.find(value => value === entry.category);
    if (!category) throw new Error("Unknown changelog category");
    for (const { label, href } of entry.links) {
      // Keep the release history on curated public routes; no raw PR links,
      // private destinations, protocol-relative URLs, or executable URLs.
      if (
        !label.trim() ||
        !/^\/(?:[a-z0-9]+(?:-[a-z0-9]+)*(?:\/[a-z0-9]+(?:-[a-z0-9]+)*)*)?(?:#[a-z0-9]+(?:-[a-z0-9]+)*)?$/.test(href) ||
        /^\/(?:api|app|account|dashboard|login|mfa)(?:\/|#|$)/.test(href)
      ) {
        throw new Error("Changelog links must point to public site pages or fragments");
      }
    }
    return { ...entry, category };
  });
}

export function createChangelog(
  released: readonly ({ category: string } & Omit<ChangelogEntry, "category">)[],
  development: readonly ({ category: string } & Omit<ChangelogEntry, "category">)[],
) {
  const releasedEntries = validateEntries(released);
  const developmentEntries = validateEntries(development);
  const allIds = [...releasedEntries, ...developmentEntries].map(entry => entry.id);
  if (new Set(allIds).size !== allIds.length) {
    throw new Error("Changelog IDs must be unique across released and development entries");
  }

  // Default, unknown and production origins never receive preview entries.
  // The caller uses the same deployment-origin setting as the public robots metadata.
  return (origin?: string) => ({
    released: releasedEntries,
    development: origin === developmentSiteOrigin ? developmentEntries : [],
  });
}
