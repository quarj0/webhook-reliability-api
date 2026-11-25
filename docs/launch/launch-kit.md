# Hookstride launch kit

Use this kit for current product descriptions, not as a historical release record. Hookstride supports both outgoing signed webhook delivery and incoming provider verification and routing. Incoming source availability is deployment-controlled; confirm the live feature configuration before publishing availability claims. Do not claim an uptime SLA, guaranteed delivery, enterprise certification, customer adoption or a measured high-volume capacity that has not been demonstrated.

## Positioning

Hookstride sends signed application events and verifies incoming webhooks from Stripe, Paystack, GitHub and custom HMAC senders. Route verified incoming events by type, exact field match or trusted reference to one or more destinations. Inspect delivery attempts, retry eligible failures automatically and replay terminal deliveries. Outgoing delivery supports idempotent ingestion and bounded fan-out. Developers keep control of business logic and receiver-side deduplication. The API, CLI and dashboard are included on every plan.

- Free: 1,000 accepted events per calendar month, no card required.
- Team: GHS 99 for a 30-day prepaid pass; 100,000 accepted events per calendar month while active.
- Flex: GHS 30 per 10,000 credits; credits carry forward until consumed.

These plans share core features. They differ in allowance and payment model. Workspace roles still restrict privileged actions. Automatic retries and idempotent duplicates do not consume additional allowance; manual replays do. Checkout settles in GHS; other displayed currencies are estimates. There is no automatic renewal or surprise overage billing.

## Product Hunt fields

**Name:** Hookstride

**Tagline:** Reliable webhook delivery and incoming event routing

**Description:** Send signed application webhooks and route verified incoming events with automatic retries, searchable delivery logs and replay. Hookstride supports Stripe, Paystack, GitHub and custom HMAC sources, event filters, trusted reference routing and fan-out. Use the API, CLI and dashboard with a free tier and prepaid pricing.

**Topics:** Developer Tools, APIs, SaaS (choose the closest available topics).

**Website:** https://hookstride.com

**Pricing:** Free tier and prepaid paid plans. Verify live prices at https://hookstride.com/#pricing before submitting.

## Maker comment

I built Hookstride to make webhook delivery easier to manage between applications.

Send events through the API or CLI, or connect a supported incoming sender and configure routing in the dashboard. Inspect signed requests, retries and delivery results. Your receiver verifies the signature, handles duplicate event IDs and runs your business logic.

You can start with 1,000 accepted events each calendar month for free. Team provides a prepaid 30-day pass; Flex provides credits that carry forward. The core features are the same on every plan, with no automatic renewal.

I'd appreciate feedback on first-time setup, delivery logs and the CLI. What would make it easier to send and troubleshoot your first event?

## Gallery and submission

Use the existing brand logo and genuine screenshots of the public homepage, documentation and pricing. For dashboard screenshots use a dedicated demo project, with synthetic payloads and no credentials or personal data. Screenshots should reflect the deployed release. Include genuine incoming source and routing screenshots after verifying availability in the deployed environment. Never expose signing secrets or real customer payloads.

The maker submits from their personal Product Hunt account at https://www.producthunt.com/posts/new. Preparing this kit does not publish or schedule the listing. Invite feedback without asking for upvotes.

## Historical launch preparation notes

At the time these launch preparation notes were recorded, production used Supabase; the proposed Neon cutover has not happened and existing data is preserved. An encrypted production archive was uploaded to R2 and verified by download; the hourly task was configured and its Execute-now run passed. An actual restore rehearsal and off-host recovery-key copies remain deferred. Do not describe backup upload verification as a tested recovery procedure.

Public health and readiness monitors have been configured with alerts. Database probes use the configured six-hour sample interval; dashboard delivery outcomes and sampled status are not historical service uptime.

Before publishing or updating a listing, check the deployed homepage, sign-in, first delivery, incoming source setup and routing, pricing, docs, support and mobile navigation. Do not reuse historical operational status as current evidence.
