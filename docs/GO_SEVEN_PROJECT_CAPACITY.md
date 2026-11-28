# Strict eligible-capacity regression

Keep overload isolation and eligible capacity separate. Existing overload test still offers 800 requests to a project limited to 10/s plus 80 each to two quiet projects. Both quiet projects must now receive 100% acceptance; expected throttling of the overloaded project remains necessary.

The second test offers 4,160 requests in eight seconds: five projects at 100/s each and two at 10/s. Each project has 2,000 event allowance and a test-only shared token bucket at 100/s with burst 100. No generator misses, HTTP rejections, unexpected errors or accounting divergence are allowed. Require all 4,160 accepted, exactly reconciled to usage, events, pending outbox and receipts. The generator schedules every 10 ms independent of response completion.

Candidate admission settings for this fixture: 32 concurrent requests per project, 224 total; 64 globally bounded authorization lookups and 16 per credential, 12 active writer admissions, bounded waiting with a two-second ceiling. These are test inputs, not deployed settings. Existing runtime defaults are preserved. Capacity results will determine whether the settings are suitable for a later configurable rollout. A failed fixture indicates a bottleneck to investigate, not permission to reduce the acceptance target.

This is a disposable database intake test, not a delivery throughput benchmark or production guarantee. Continue with sustained-load and real proxy-path validation before hosted dev promotion. No changes to production or frontend.
