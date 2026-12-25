# Review-only billing continuity preview

This frontend-dev review candidate embeds a visibly non-payable Custom card and candidate estimator alongside the current offers on pricing, homepage and guarded disconnected dashboard. Its arithmetic and fixtures are exact mirrors of the separate #1203 review-only route and #893 canonical Python catalog. It does not replace the current catalog, alter billing API, checkout, entitlement, payment history or provider calls. It is an illustration for review, not an authorized commercial offer, entitlement, payment quote or deployment instruction.

The canonical source is backend billing continuity PR #893, exact commit `a0d8cd1be395399d58ace51c9f3bafd5bc6774a0`:

- `apps/billing/continuity_pricing.py` (Git blob `9ebb14f77ce7c057f0fba36f742c7e210db7ea96`).
- `tests/fixtures/continuity_pricing_v2.json` (Git blob `4d4e3e0326833426ef157428ad60bd8f3720d8b7`). The same bytes are vendored here without editing vectors.
- `src/data/continuity-pricing-v2.json` is a catalog-only projection of that fixture, so the browser bundle need not carry test vectors.

Regenerate the projection from the vendored generated fixture, not by manually editing rates:

```sh
python3 - <<'PY'
import json
from pathlib import Path
fixture = json.loads(Path('tests/fixtures/continuity_pricing_v2.json').read_text())
Path('src/data/continuity-pricing-v2.json').write_text(json.dumps({'catalog': fixture['catalog']}, indent=2) + '\n')
PY
```

The Playwright parity test asserts the catalog exactly equals the generated backend catalog and validates every authoritative Python quote vector, including line rounding and proposed payload-credit weighting. The browser estimator uses exact rational-cent cumulative rounding only for previews. In production, any eventual quote must be generated and validated by the approved backend, with explicit customer consent, spending protections, merchant/payment, tax and currency review, grandfathered purchase terms, and measured capacity/cost validation. Do not wire this draft to payment or replace the active pricing page before those gates are approved.

Catalog `continuity-draft-3` quotes 7–90 whole retention days at the included Custom price, default 90. Above that, exact 30-day increments through 360 retain the original add-on price.
