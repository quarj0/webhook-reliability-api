# Production release receipts in R2

This affects CI handoff only, not traffic, migrations, or feature enablement. The
existing GitHub artifact transport remains the default while R2 is provisioned.

1. In the existing Cloudflare account, create a **private Standard** bucket named
   `hookstride-production-receipts`, without public access. Add a 14-day life cycle
   to the `production-receipts/v1/` prefix. Never use the diagnostic bucket.
2. Create two bucket-scoped R2 S3 credential pairs: Object Read & Write for the CI
   publisher, Object Read Only for the production verifier. Confirm neither credential
   can access the diagnostics bucket and that diagnostics credentials cannot write
   production receipts.
3. In GitHub Actions set `HOOKSTRIDE_RELEASE_R2_ENDPOINT` and
   `HOOKSTRIDE_RELEASE_R2_BUCKET` variables, and save the writer as
   `HOOKSTRIDE_RELEASE_R2_WRITE_ACCESS_KEY_ID` and
   `HOOKSTRIDE_RELEASE_R2_WRITE_SECRET_ACCESS_KEY` secrets. Never commit credentials.
   Limit repository write access; where supported, use a protected release environment
   before adding any other trusted publishers. The verifier does not accept an R2
   object on its own even if another writer can alter the bucket.
4. Install AWS CLI v2 on the production host. Put the same endpoint and bucket,
   `HOOKSTRIDE_RELEASE_R2_READ_ACCESS_KEY_ID`,
   `HOOKSTRIDE_RELEASE_R2_READ_SECRET_ACCESS_KEY`, and the existing scoped
   `HOOKSTRIDE_GITHUB_READ_TOKEN` (Actions and Contents read) in the verifier's
   protected host configuration. Install the updated verifier and its companion
   modules together. Never copy writer credentials to the production host.
5. After verifying private bucket access, set
   `HOOKSTRIDE_RELEASE_RECEIPTS_TRANSPORT=r2` in GitHub Actions. The next approved
   main push rehearses the image, publishes it, creates one receipt at an exact
   revision/run/attempt key without overwriting, and records its hash in that exact
   GitHub job. Changing the variable does not create a receipt for older failed runs.
6. Run `python3 scripts/ops/verify_production_candidate.py RUN_ID` on the host.
   It checks the successful current-main run, exact Docker job and attempt, and
   requires the R2 bytes to match the authenticated job checksum. It never starts
   containers or changes routing. Only after it passes, follow the private readiness,
   database compatibility and rollback checks before promoting traffic.

To restore legacy behavior for a future validated run, clear the transport variable.
An invalid or unavailable R2 receipt for a run that used R2 never falls back.
