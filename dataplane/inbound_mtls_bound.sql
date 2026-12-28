-- A customer token is never stored as a normal API key. The internal digest
-- is independent random data (not derived from any bearer credential). Legacy
-- readers can only derive ordinary API keys by hashing their raw token.
CREATE TABLE IF NOT EXISTS hookstride_data.inbound_mtls_keys (
    external_digest bytea PRIMARY KEY CHECK (octet_length(external_digest)=32),
    internal_digest bytea NOT NULL UNIQUE REFERENCES hookstride_data.api_keys(digest) ON DELETE CASCADE,
    certificate_fingerprint bytea NOT NULL CHECK (octet_length(certificate_fingerprint)=32),
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    environment text NOT NULL CHECK (environment='production'),
    generation uuid NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    revoked_at timestamptz,
    CHECK (external_digest <> internal_digest)
);
