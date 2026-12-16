# Hookstride replacement dashboard

The supplied 5,208-line prototype (December 16, 2026) is the baseline. The earlier screencast was reviewed as a visual reference; the later TSX takes precedence. The original dark zinc/indigo interface and feature set are retained, with scoped card-spacing rules. The JSX module keeps the prototype's dynamic state; the route and preview API boundary are typed.

## Modes and integration boundary
Testing uses seeded mock data. Production is an explicitly labelled local preview with empty operational data at startup. It is not a live dashboard. No existing backend endpoint is requested by this dashboard; the client always reports that the new backend is not connected. The public site and its authentication/API handlers are unchanged; its legacy global support widget is suppressed on both dashboard routes.

The backend must derive contracts from the new UI rather than making the UI conform to legacy implementations. The four original action paths in the preview client are provisional contract names, not compatibility requirements. Routing and customer-portal readiness probes are also placeholders. The replacement backend must implement real identity, workspace/project isolation, authorization, billing, telemetry, source verification, destination delivery, routing, recovery, alerts and support before any production deployment. Demo credentials, simulated payments, codes and delivery outcomes must never be treated as real.

Known follow-up: split the large JSX prototype into typed domain modules, establish persistent (rather than in-memory) project/environment-scoped data and finalize contracts against each interaction. The preview now scopes operational state by project and environment; workspace and account state is shared as an account-level fixture. It is not production-ready. New Playwright acceptance checks cover all 15 screens, card spacing at 1366×768 and 390×844, scope isolation, test dispatch, and the no-legacy-API boundary.
