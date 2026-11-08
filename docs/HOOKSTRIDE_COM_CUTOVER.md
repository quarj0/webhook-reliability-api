# Hookstride.com production cutover

**Production frontend:** https://hookstride.com  
**Production API:** https://api.hookstride.com  
**Documentation:** https://hookstride.com/docs

This checklist covers configuration **outside Git** as well as the repository. A GitHub merge alone does not set Coolify domains, Cloudflare DNS, Google OAuth credentials, or provider webhooks. Do not delete existing endpoints until clients and external providers have migrated.

## Cloudflare frontend

- Keep **both** `hookstride.com` and `www.hookstride.com` attached to the existing production Worker `webhook-reliability-api`. Both are declared in `frontend/cloudflare.config.ts` so strict Cloudflare deployments preserve the Dashboard configuration.
- Use `pnpm deploy:vinext` on `main`; `pnpm run deploy:dev:vinext` still targets the isolated development Worker.
- Configure a Cloudflare **301 Redirect Rule** from `https://www.hookstride.com/*` to `https://hookstride.com/*`, preserving paths and query strings. Registering `www` as a Worker custom domain is not itself a redirect. Check the rule separately after deployment.
- Confirm that `https://hookstride.com/robots.txt` links to `https://hookstride.com/sitemap.xml` and the sitemap contains only the new production public URLs.
- In the **production Worker**, configure `HOOKSTRIDE_SESSION_SECRET`, `GOOGLE_OAUTH_CLIENT_ID`, and `GOOGLE_OAUTH_CLIENT_SECRET` as Cloudflare secrets. These bindings are declared in `frontend/cloudflare.config.ts`; reconcile any existing plaintext OAuth client-ID binding with the newly declared secret before deploying. Do **not** place values in Git.
- The frontend computes the callback `https://hookstride.com/api/auth/google/callback` from its existing `HOOKSTRIDE_PUBLIC_SITE_ORIGIN` binding; it does not require a separate `HOOKSTRIDE_GOOGLE_REDIRECT_URI` Worker variable. In Google Cloud, add that **exact authorized redirect URI** and the JavaScript origin `https://hookstride.com` as appropriate. Keep separate development credentials/redirects.
- If the OAuth consent screen requires an authorized domain, ensure the new domain is verified there.

## Coolify API

- Add Cloudflare DNS `api.hookstride.com` pointing at the correct Coolify/server routing target. In Coolify, bind **https://api.hookstride.com** to the API service on internal port 8000 and verify the TLS certificate.
- Set `DJANGO_ALLOWED_HOSTS=api.hookstride.com`, **not** `hookstride.com`. Temporarily include `api.hookstride.voteeasy.net` in the comma-separated list if existing webhook providers still post to that hostname.
- Keep `HOOKSTRIDE_FRONTEND_ORIGIN=https://hookstride.com` to construct trusted payment return URLs. It defaults to this origin in `docker-compose.coolify.yml`, but check the deployed Coolify variable for an old override.
- Verify `/health/`, `/ready/`, authentication endpoints, webhook ingestion, and the delivery pipeline after DNS cutover.
- Retain the existing database, secrets, workers and network egress protections.

## Email and payment providers

- Verify `hookstride.com` as an email sending domain in Resend. Set `AUTH_EMAIL_FROM` to a verified sender on the new domain (for example `Hookstride <no-reply@hookstride.com>`) if you are ready to switch from the existing sender. Keep `RESEND_API_KEY` private.
- Verify SPF, DKIM and DMARC DNS records before relying on the new sender. Resend Receiving is not needed for outbound verification emails.
- Update Paystack webhook configuration to the new API endpoint `https://api.hookstride.com/billing/webhooks/paystack/` **only after** verifying it accepts signed events. Preserve the old endpoint during migration. Retain `PAYSTACK_WEBHOOK_SECRET` and existing Paystack keys.
- Test a full Google login, email code/MFA, Paystack test payment, destination creation, incoming webhook and delivery before final retirement of old addresses.

## CLI and integrations

- The CLI source now defaults to **production** at `https://api.hookstride.com`; use `hookstride --env dev` for development or `--api-url` to select a specific HTTPS origin.
- Installing CLI users do **not** get code changes until a new version is published to PyPI. Verify `hookstride-cli` release and upgrade instructions separately. Do not silently publish a new version from a domain PR.
- Leave existing API endpoints alive for current API tokens, callback URLs, integrations and webhook senders until their configurations have been migrated.

## Redirects and SEO

- On the **voteeasy.net** Cloudflare zone, create a **301 permanent redirect** from `https://hookstride.voteeasy.net/*` to `https://hookstride.com/*`, preserving the path and query string, **after** the new site is verified. This rule is managed in Cloudflare, not in the Django/Next.js repository.
- Do **not** redirect signed webhook POSTs on `api.hookstride.voteeasy.net`. Keep the old API hostname routed to the same backend temporarily or migrate each sender before retiring it.
- Existing sessions on the old frontend hostname will not automatically transfer; users should sign in again on the new domain.
- Submit `https://hookstride.com/sitemap.xml` in Google Search Console and inspect the new homepage and docs. Monitor old-to-new redirects and crawl/indexing status.
- Google Search Console's **Test Live URL** must report **indexing allowed** for `https://hookstride.com/` and `/docs`. The old deployed Worker had returned a `noindex` meta tag and canonical `https://hookstride.voteeasy.net/docs`. Do not treat a successful HTTP 200 fetch as sufficient. After the new Worker deploys, run the strict SEO smoke check below, then retest both URLs in Search Console. Historic reports may lag behind the live test.
- Do not repoint the dev Worker to production. Independently verify `api-dev.hookstride.com` before using it for beta testing; the previously established backend development hostname was `api-dev.hookstride.voteeasy.net`.

## Pre-merge verification

Run `bash scripts/check-production-domain.sh` from a network-enabled environment, or review the read-only GitHub Actions production-domain check for this pull request. Before deployment, the script checks reachability and **warns** about live robots/sitemap content from an older Worker release. After deploying the changes, run `HOOKSTRIDE_STRICT_SEO=1 bash scripts/check-production-domain.sh` to require the homepage/docs to have no `noindex` directives, to have canonical links on `hookstride.com`, and to require the robots/sitemap files to reference the new domain. It does **not** replace OAuth, payment, inbound webhook, or authenticated end-to-end tests.

**Only merge the production domain PR into `main` when automated checks and reviews pass and the domain cutover has been verified.**
