# Frontend release integration candidate

Base: frontend-dev 950584944ea1bb30fd598390858446cf677eec91.

Integrated exact candidate heads, preserving their ancestry:
- #381 and #399: Shopify copy and supported routing controls (1274fd3).
- #385 and #391: recovery health and paginated destination management (7f190de).
- #389: recovery alert settings (6fd42c4).
- #390: local forwarding guide (3499d88).
- #394: 61 distinct API reference operations with equivalent paths consolidated (43d4423).
- #397: exact destination filtering (969098e).
- #398: workspace allowance accounting (b6c144b).
- #403: two additional homepage examples (cae7f40).

The individual feature branch workflow additions are consolidated into a single explicit runtime regression step. Preserve the existing TypeScript, build, Vinext, browser, copy, security and catalog-parity gates. Added a browser check for eight homepage cards and overflow at mobile/tablet/1366 widths.

#401 and #402 are deliberately excluded until their pending reviews and overlapping dependencies are resolved. They should be applied on top of the verified integration candidate, not independently overwrite incoming page or workflow changes.

Release requirements: full exact-head Next.js CI (typecheck, both builds, existing desktop/mobile Playwright suite, all regression tests); review integrated diff; then development deployment and authenticated hosted acceptance against current backend-dev. The private hosted configuration is opt-in and must use synthetic fixtures. Verify actual deployment SHA, recovery/alerts, usage and billing, forwarding and routing compatibility. No production deployment, paid traffic activation, or live notifications. Individual prior reviews are not a review of this combined commit. No test pass is claimed here.
