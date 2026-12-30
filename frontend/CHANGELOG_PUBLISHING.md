# Publish a public Hookstride release note

The public `/changelog` page is curated, not a Git commit feed. No database, admin account, external service or runtime API is needed.

## After a verified production release

1. Confirm the exact production deployment succeeded and the customer-visible behavior is present on the production website/API. A merge, green CI or development-only deployment is **not** proof of release. For a package, verify the published registry version as well.
2. Add a reviewed entry at the top of `src/data/changelog-released.json`. Use the UTC date actually released, a permanent unique date-prefixed lowercase slug, one category (`New`, `Improvement`, `Fix`, `Documentation`, `Billing`, `Security`), a concise title, one summary, customer-facing highlights and links to public pages or sections. Multiple related fixes can be one entry; order same-day entries newest first.
3. If it was in `src/data/changelog-development.json`, remove that preview entry in the same PR. Rewrite the copy as needed, and retain its stable ID if the date remains the same. Do not turn prospective pricing, feature flags, commission plans or internal infrastructure work into release claims.
4. Review the entry with the production promotion evidence. Keep customer-facing information clear and avoid copying commit logs, private URLs, identifiers, credentials, operational details, unapproved SLAs or security-sensitive exploit details. Check that all linked documentation exists on the release target.
5. Run the existing frontend typecheck, build and isolated browser acceptance suite via GitHub-hosted CI. Promote the reviewed entry through the usual production website release process, and verify its page and links on `hookstride.com/changelog`.

Suggested entry:

```json
{
  "id": "YYYY-MM-DD-short-stable-slug",
  "date": "YYYY-MM-DD",
  "category": "Improvement",
  "title": "A customer-facing improvement",
  "summary": "Explain what changed and why it matters.",
  "highlights": ["Explain one useful result or any action users need to take."],
  "links": [{"label": "Read the documentation", "href": "/docs"}]
}
```

## Development previews

A preview may be added only after the functionality is verified on the development website. Put it in `src/data/changelog-development.json` with the verified preview date and wording that does not imply production release or entitlement activation. Only the exact development website origin renders that separate labelled list; production and unknown origins do not render it. Remove superseded or cancelled previews.

## Initial historical records

The three public entries are the customer-facing website changes merged on 2026-12-13: compact support (#835), expanded docs (#814), and pricing cards (#811). The production domain verification of #814 succeeded, and the production homepage/docs were independently inspected on 2026-12-26: the compact launcher, 68-operation documentation including recovery/payload guidance, and revised public plan comparison were present. None of these entries claims an API migration, new billing runtime or an unverified availability promise.

The two initial previews describe #1224 and #1223 as verified development website changes on 2026-12-25, not newly released production functionality or SDK/CLI registry packages.

## December 30 public refresh

The December 30 public website promotion included the integration directory,
CLI and SDK guides, comparison and architecture pages, and browser tools.
Their public routes were checked on hookstride.com on December 30. The CLI 1.2.0
package was independently verified on PyPI on December 26. SDK guides describe
distribution status, not unverified package publication. Promoted preview entries
were removed from the development list to avoid duplicate announcements.
