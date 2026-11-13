# Hookstride launch kit

Public copy reflects outbound delivery available at launch. Incoming provider routing remains disabled for public use. Do not claim an uptime SLA, guaranteed delivery, enterprise certification, customer adoption or a measured high-volume capacity that has not been demonstrated.

## Positioning

Hookstride delivers webhook events from your backend to your customers and services with HMAC signatures, automatic retries, idempotent ingestion, delivery logs and replay. Developers keep control of business logic and receiver-side deduplication. The API, CLI and dashboard are included on every plan.

- Free: 1,000 accepted events per calendar month, no card required.
- Team: GHS 99 for a 30-day prepaid pass; 100,000 accepted events per calendar month while active.
- Flex: GHS 30 per 10,000 credits; credits carry forward until consumed.

These plans share core features. They differ in allowance and payment model. Workspace roles still restrict privileged actions. Automatic retries and idempotent duplicates do not consume additional allowance; manual replays do. Checkout settles in GHS; other displayed currencies are estimates. There is no automatic renewal or surprise overage billing.

## Product Hunt fields

**Name:** Hookstride

**Tagline:** Signed webhook delivery with retries, logs and replay

**Description:** Send signed webhooks with automatic retries, delivery logs and replay. Hookstride combines an API, CLI and dashboard with a free tier and prepaid pricing, so you can ship events without maintaining a delivery queue.

**Topics:** Developer Tools, APIs, SaaS (choose the closest available topics).

**Website:** https://hookstride.com

**Pricing:** Free tier and prepaid paid plans. Verify live prices at https://hookstride.com/#pricing before submitting.

## Maker comment

I built Hookstride to make webhook delivery easier to manage between applications.

Send events through the API or CLI, then inspect signed requests, retries and delivery results in the dashboard. Your receiver verifies the signature, handles duplicate event IDs and runs your business logic.

You can start with 1,000 accepted events each calendar month for free. Team provides a prepaid 30-day pass; Flex provides credits that carry forward. The core features are the same on every plan, with no automatic renewal.

I'd appreciate feedback on first-time setup, delivery logs and the CLI. What would make it easier to send and troubleshoot your first event?

## Gallery and submission

Use the existing brand logo and genuine screenshots of the public homepage, documentation and pricing. For dashboard screenshots use a dedicated demo project, with synthetic payloads and no credentials or personal data. Screenshots should reflect the deployed release. Do not present optional incoming routing as publicly available.

The maker submits from their personal Product Hunt account at https://www.producthunt.com/posts/new. Preparing this kit does not publish or schedule the listing. Invite feedback without asking for upvotes.

## Current operational scope

Production still uses Supabase; the proposed Neon cutover has not happened and existing data is preserved. An encrypted production archive was uploaded to R2 and verified by download; the hourly task was configured and its Execute-now run passed. An actual restore rehearsal and off-host recovery-key copies remain deferred. Do not describe backup upload verification as a tested recovery procedure.

Public health and readiness monitors have been configured with alerts. Database probes use the configured six-hour sample interval; dashboard delivery outcomes and sampled status are not historical service uptime.

Before submitting, check the deployed homepage, sign-in, first delivery, pricing, docs, support and mobile navigation. Customer purchase flow and alert failure/recovery were already confirmed by the operator; incoming routing has a separate release review and is outside this launch.
