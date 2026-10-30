# RapidAPI provider setup

1. Deploy the API over HTTPS and expose the `/rapidapi/v1/` endpoints through your RapidAPI listing.
2. In the RapidAPI Provider Dashboard, copy the API's proxy secret into the single credential `RAPIDAPI_PROXY_SECRET` in Coolify.
3. In a reviewed application release, change `RAPIDAPI_ENABLED` to `True` in `config/settings.py`, and update the `RAPIDAPI_PLAN_EVENT_QUOTAS` mapping there to match published BASIC, PRO, ULTRA, MEGA and CUSTOM limits. No plan/feature environment variables are required.
4. Keep the direct `/api/v1/` project-key endpoints available for direct customers; RapidAPI consumers do not need an internal `whrk_` key because the RapidAPI proxy identity is mapped to an isolated internal project.
5. Verify that requests reaching the origin include the expected RapidAPI headers and reject requests that do not contain the correct proxy secret.

The integration trusts RapidAPI's proxy-secret header as the provider-side ingress credential and records the RapidAPI user and subscription plan internally for project isolation and quota enforcement.
