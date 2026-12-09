# Private CI diagnostics on R2

Create a dedicated private Standard R2 bucket (suggested: hookstride-ci-artifacts). Do not reuse application data buckets or enable public access. Scope an R2 Object Read & Write token to this bucket only.

Actions variables: CI_R2_ENDPOINT (https://<account-id>.r2.cloudflarestorage.com), CI_R2_BUCKET, HOOKSTRIDE_R2_ARTIFACTS_ENABLED (true only after smoke passes). Actions secrets: CI_R2_ACCESS_KEY_ID and CI_R2_SECRET_ACCESS_KEY. Each runner uses an available AWS CLI v2 or automatically installs the pinned, PGP-verified AWS CLI 2.43.6 into job-local runner temp storage without sudo. Bootstrap requires curl, gpg and unzip; credentials are only supplied to the subsequent upload step. The smoke workflow forces bootstrap to verify the fallback. Never commit credentials. Run R2 artifact storage smoke: upload, download, compare and delete a synthetic object.

Set lifecycle expiration for diagnostics/ to 3 days, security/ to 14 days and smoke/ to 1 day. Live smoke traces may contain sensitive information; leave HOOKSTRIDE_R2_LIVE_TRACES_ENABLED unset unless reviewed and sanitized. Integration traces must contain synthetic data only.

Archives are capped at 100 MiB. Object keys include repository, run ID and attempt. Diagnostic upload failures do not bypass validation. Disable uploads by setting HOOKSTRIDE_R2_ARTIFACTS_ENABLED=false. Production candidate and SDK release handoff artifacts are deliberately unchanged; migrate them with their consumers and a separate protected trust boundary.
