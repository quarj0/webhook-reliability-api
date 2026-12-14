# RapidAPI provider setup

1. Deploy the API over HTTPS and expose the `/rapidapi/v1/` endpoints through your RapidAPI listing.
2. In the RapidAPI Provider Dashboard, copy the API's proxy secret into `RAPIDAPI_PROXY_SECRET` and set `RAPIDAPI_ENABLED=1`.
3. Configure the plan quotas in the environment to match the limits you publish for BASIC, PRO, ULTRA, MEGA, and optionally CUSTOM.
4. Keep the direct `/api/v1/` project-key endpoints available for direct customers; RapidAPI consumers do not need an internal `whrk_` key because the RapidAPI proxy identity is mapped to an isolated internal project.
5. Verify that requests reaching the origin include the expected RapidAPI headers and reject requests that do not contain the correct proxy secret.

The integration trusts RapidAPI's proxy-secret header as the provider-side ingress credential and records the RapidAPI user and subscription plan internally for project isolation and quota enforcement.
