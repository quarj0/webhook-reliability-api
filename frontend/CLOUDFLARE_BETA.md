# Hookstride beta frontend on Cloudflare Workers

This is for the **`dev` branch only**, never production `main`. The Cloudflare Worker should have a **distinct name**, for example `hookstride-dev`. The existing Django production host `hookstride.voteeasy.net` must remain unchanged.

## What is already committed

- The Django-template-parity Next.js frontend and Django backend changes were integrated into `dev` via PR #34.
- The static browser stylesheet is generated from the Django design and checked in.
- The original Next.js build/test suite is retained.

## One-time prerequisite: commit local Vinext setup

The working Ubuntu checkout had local, uncommitted Vinext/Cloudflare setup. **Those files are not yet part of `dev`**. Cloudflare cannot build Vinext until the following local files are committed together:

- `frontend/package.json` (including `dev:vinext` and `build:vinext`)
- `frontend/package-lock.json` (matching `package.json`)
- `frontend/vite.config.ts`
- `frontend/cloudflare.config.ts`
- `frontend/.gitignore` if locally modified

Preserve the tested `@cloudflare/vite-plugin`, `@vinext/cloudflare`, `vinext` and Vite dependency versions already installed locally. Do **not** commit `.env.local`, `.env`, `.dev.vars`, `next-env.d.ts`, generated `.cloudflare`/output, or accidental files such as `cd`.

Before pushing, inspect `cloudflare.config.ts`: the application Worker name must refer to a new, isolated beta Worker (e.g. `hookstride-dev`) and **must not target any existing production Worker**.

```bash
cd ~/webhook-reliability-api
git fetch origin
git switch dev
git pull --ff-only

cd frontend
npm run typecheck
node scripts/sync-django-styles.mjs --check
npm run build:vinext

git add package.json package-lock.json vite.config.ts cloudflare.config.ts .gitignore
git diff --cached --check
git diff --cached --name-only
# Double-check: the staged paths contain no credentials or .env files.
git commit -m "chore(dev): configure Vinext Cloudflare Workers beta deployment"
git push origin dev
```

## Cloudflare Workers Builds (Git-connected)

1. In Cloudflare, create **a new Worker** with Git integration; choose the private GitHub repository `quarj0/webhook-reliability-api`.
2. Set the **deployment branch to `dev`** (not `main`). For a monorepo, set the root directory to **`frontend`**.
3. Build command: `npm run build:vinext`.
4. Deploy command: `npx @vinext/cloudflare deploy` (the current documented vinext Cloudflare deploy command).
5. Use your **new beta Worker name**, not the production Django Worker or existing production hostname.
6. Configure runtime variables and secrets in the **beta Worker**:
   - `HOOKSTRIDE_BACKEND_ORIGIN`: reachable HTTPS URL of a **separate staging Django backend**.
   - `HOOKSTRIDE_PUBLIC_API_ORIGIN`: same staging API origin, for accurate docs and examples.
   - `HOOKSTRIDE_SESSION_SECRET`: strong random value in Worker secrets.
   - `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` (if testing Google OAuth).
   - `HOOKSTRIDE_GOOGLE_REDIRECT_URI`: the beta Worker's exact `https://...` origin + `/api/auth/google/callback`.
   - Any additional variables your backend integration requires; use `frontend/.env.example` as the checklist.
7. Register the beta callback URI with Google Cloud and configure Django trusted origins/hosts and redirect/security settings for that beta frontend.
8. Confirm the Worker works at its generated `workers.dev` URL **before** optionally assigning a distinct beta hostname.
9. Once configured, subsequent commits to **`dev`** deploy through Cloudflare's connected Git branch; production `main` is not updated.

**Important**: the frontend alone does not create an isolated staging Django backend. Pointing beta frontend requests at production would mutate production project data during billing, events and credential testing. Use a staging backend and test payment credentials when possible.

## Local manual deploy (alternative)

If you prefer to deploy directly from Ubuntu after authenticating with Cloudflare:

```bash
cd ~/webhook-reliability-api/frontend
npm run build:vinext
npx @vinext/cloudflare deploy
```

The **beta Worker name and account** in your local `cloudflare.config.ts` must be verified before running the deploy command.

## Beta acceptance checks

Test light/dark persistence, hamburger navigation, docs code styling, login/signup including Google OAuth and MFA, projects and role permissions, destinations and signing secrets, API-key lifecycle, events and replays, team invitations, and **project-scoped** Paystack billing. Compare desktop and mobile screens side-by-side with Django production templates.
