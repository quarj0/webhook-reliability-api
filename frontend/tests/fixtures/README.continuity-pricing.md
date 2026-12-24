# Review-only billing continuity preview

The `/pricing/proposal` route is a separate draft, excluded from existing public navigation and sitemap and marked noindex/nofollow. It does not alter the active pricing route, authenticated dashboard, billing API, checkout or provider calls. It is an illustration for review, not an authorized commercial offer, entitlement, payment quote or deployment instruction.

The canonical source is backend billing continuity PR #893, exact commit `e29dd1c01c41f70dbe61c0d9a09b4910b6e3e237`:

- `apps/billing/continuity_pricing.py` (Git blob `d8c0250c3608c75b25478004438aa4729f3972d8`).
- `tests/fixtures/continuity_pricing_v2.json` (Git blob `0908dfe4417355ebfbb561da7680f026128f9524`). The same bytes are vendored here without editing vectors.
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
