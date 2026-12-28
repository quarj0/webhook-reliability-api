# Workspace SAML SSO (Team and Custom)

## Supported protocol and access model

The Django control plane supports SP-initiated SAML with PySAML2 7.5.5,
XMLSec (distro OpenSSL CLI), locked Python dependencies and defusedxml DTD/entity
protection. The supported interoperability profile requires HTTP Redirect
AuthnRequest, HTTP POST Response, persistent NameID, exactly one assertion,
**both response and assertion signed**, exclusive canonicalization and
SHA-256 or stronger signature/digest algorithms. The SP validates exact issuer,
audience, recipient, destination, InResponseTo, bounded validity windows,
unique XML IDs and approved signature transforms. It builds trust exclusively
from one pinned public X.509 certificate; no remote metadata retrieval,
unsolicited or encrypted assertions, email linking, automatic provisioning,
role promotion or IdP-initiated login is supported.

SAML is included on every active Team plan and current approved Custom
(Enterprise) commercial agreement. Free and Flex do not include SAML.
An active, exact-workspace standard Team entitlement comes from verified
direct billing with a current paid period, or an explicit operator-managed
manual Team plan. No synthetic Custom agreement or per-workspace feature
allowlist is necessary. A separate per-feature pilot grant is retired and
never converted into paid entitlement. Commercial eligibility is independent
of IdP/domain setup and deployment readiness.
Workspace configuration and subject mapping require its active owner with a
fresh existing local MFA session. Certificate changes invalidate prior bindings
and tokens; entitlement expiry/revocation and inactive members deny access.
Database-enforced membership changes invalidate earlier subject bindings even
when a removed or demoted member is later restored, including bulk writes or
older rolling-deployment binaries. The public login endpoints use the existing
anonymous authentication throttle and a bounded per-workspace pending request
limit. A local disposable PostgreSQL suite validates concurrent ACS replay
consumption and the durable membership revocation fence.
Changing trust or replacing the entitlement authority requires confirming
member bindings again. An uninterrupted Team renewal preserves the configured
IdP and bindings; lapse, cancellation, refund-driven loss of entitlement,
plan/authority changes, workspace deactivation and backing project ownership
changes fence off the old
trust even when a later purchase becomes active. Archiving the paid backing
project does not void the workspace purchase. A fresh authenticated owner
must reconfigure and bind subjects after an interrupted purchase. Team SAML
sessions and DNS verification leases are bounded to the verified paid period
at issuance; a renewed period may require signing in or renewing domain proof
again, but it never resets uninterrupted pinned trust. Existing passwordless email and
Google login remain independent fallback routes. Local enrolled MFA is always
required for SAML; the IdP proof cannot enroll or skip the authenticator.
SAML-issued `whrsam_` sessions are confined to an explicit workspace and
approved project routes, never global account security, management token,
staff/support administration or another workspace. Older deployments only
recognize the `whrctl_` family, so they cannot mistake a SAML proof for a
global credential. The short-lived browser transaction, response/assertion IDs
and MFA handoff are durably consumed once, with scheduled retention cleanup.
Only certificate fingerprints and membership UUIDs, not raw assertions,
subjects, certificates, credentials or MFA codes, go into audit events.

Production deployment is not part of this dev release. The feature is usable
only when the deployment has an explicitly pinned HTTPS
`HOOKSTRIDE_SAML_SP_ORIGIN`, canonical HTTPS frontend origin, and an entitled,
configured workspace. Dev Compose pins
`https://api-dev.hookstride.com`; no production origin is introduced.

## Dashboard configuration

The owner signs in normally with its confirmed authenticator, then opens
**Workspace & Team → Enterprise SAML SSO**. The settings disclose the SP entity
ID/metadata URL and ACS URL for the exact workspace. Supply the IdP entity URI,
exact HTTPS SSO redirect and one public signing certificate (PEM only).
Configure the IdP to emit persistent NameIDs and sign the response and its
assertion. Assign each persistent NameID to an existing workspace membership.
Never copy an email address as the subject unless the IdP independently issues
that exact, immutable persistent identifier. Members must already have a
Hookstride MFA authenticator to complete SAML. Keep an independent owner
email/Google authentication recovery path.

## Disposable deployed-dev acceptance (operator approval required)

The following fixture is explicitly restricted to the canonical Hookstride
**development** API. It generates one short-lived public signing certificate
and a random opaque test subject/passcode, and authenticates only a single
specified workspace. Do not use a customer's real account or any production
workspace. A designated operator must explicitly authorize an isolated development
commercial-contract test fixture after confirming the dedicated test workspace UUID.

1. After the reviewed runtime and frontend commits have deployed to dev,
   create a disposable dev workspace and owner, enroll local MFA, then locate
   the exact UUID on the **dev** dashboard. Identify the running dev Django
   API container in Coolify (not the production container). Confirm its public
   origins before mutating it. Commands below use placeholders; they do not
   contain private credentials.

   ```bash
   DEV_API_CONTAINER=<verified-dev-django-api-container>
   TEST_WORKSPACE_ID=<disposable-dev-workspace-uuid>
   docker exec "$DEV_API_CONTAINER" python manage.py shell -c \
     'from django.conf import settings; assert settings.HOOKSTRIDE_SAML_SP_ORIGIN == "https://api-dev.hookstride.com"; assert settings.HOOKSTRIDE_FRONTEND_ORIGIN == "https://hookstride-dev.quarjoba.workers.dev"; print("Verified development origins")'
   ```

2. Record an explicitly approved two-hour **synthetic dev commercial
   agreement fixture** (UTC timestamps, not a purchase and never production).
   This exercises the same canonical Enterprise policy as any actual approved
   agreement. Run only after the assertion above succeeds and the operator
   has approved this disposable commercial-contract fixture.

   ```bash
   STARTS_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
   EXPIRES_AT=$(date -u -d '+2 hours' +%Y-%m-%dT%H:%M:%SZ)
   CONTRACT_REF="dev-saml-fixture-$(date -u +%Y%m%d%H%M%S)"
   docker exec "$DEV_API_CONTAINER" python manage.py record_enterprise_contract \
     "$TEST_WORKSPACE_ID" --approve-reference "$CONTRACT_REF" \
     --valid-from "$STARTS_AT" --valid-until "$EXPIRES_AT"
   ```

3. On an isolated development fixture host, create an empty private directory
   **parent** and install XMLSec from the OS package manager. From the reviewed
   source checkout, use the following command with an HTTPS URL under your
   existing authorized dev reverse proxy. The fixture listens exclusively on
   loopback; the temporary HTTPS proxy must route only `/sso` to
   `127.0.0.1:9213`. Do not expose the fixture directory, weaken TLS, or
   retain the reverse proxy after testing.

   ```bash
   uv sync --frozen --all-groups
   export DJANGO_SETTINGS_MODULE=config.settings
   FIXTURE_DIR="$HOME/hookstride-saml-dev-$(date -u +%Y%m%d%H%M%S)"
   IDP_SSO_URL=https://<authorized-disposable-dev-idp-host>/sso
   uv run python -m scripts.saml_dev_fixture \
     --workspace "$TEST_WORKSPACE_ID" --public-sso "$IDP_SSO_URL" \
     --directory "$FIXTURE_DIR" --port 9213
   ```

   The fixture prints the IdP entity ID, URL and certificate path (public
   settings only). Its `test-passcode.txt` and private signing key are mode
   0600; never pass them in a command-line argument, Git, issue, or dashboard.
   On the dev workspace SAML screen, paste the printed issuer/URL and the
   public `dev-idp.pem` only. Bind the test owner's membership to
   the exact opaque value in `test-subject.txt`. The fixture passcode is
   entered only in the HTTPS test IdP browser form.

4. If you have an authorized disposable DNS domain for this fixture, first
   verify its exact TXT challenge in Workspace & Team → Enterprise SAML SSO
   as described in Company email domain discovery below. Sign out of the
   ordinary Hookstride session, open the dev login screen, choose Enterprise
   SSO, and enter a work-email address at that verified test domain. This
   exercises discovery without sending the email local part. Without an
   authorized disposable DNS domain, exercise the backward-compatible
   workspace-only start directly at
   `https://hookstride-dev.quarjoba.workers.dev/api/auth/saml/start?workspace=<disposable-dev-workspace-uuid>`;
   this bypasses discovery only, not SAML signatures or MFA. Authenticate with
   the disposable fixture passcode, click Return to Hookstride dev, then enter the
   owner's existing authenticator code. Verify the dashboard lists only this
   workspace and its projects; attempt a distinct authorized test workspace
   ID, global management-token route and old SSO handoff and verify denial.
   Confirm sign-out, owner normal-email login and subject unbind/revocation.
   The tests in `tests/test_saml_workspace_login.py` cover the underlying
   signed API path locally, including no unbound subjects, replay denial,
   cross-tenant isolation, MFA and distinct session family. A local test is
   not a deployed browser acceptance receipt.

5. Clean up first by using the same explicitly verified dev container and
   workspace UUID to revoke the entitlement; then stop the fixture and
   remove only its temporary HTTPS route. Dispose of the generated fixture
   private directory and disposable workspace after testing. Do not revoke
   any unrelated workspace.

   ```bash
   docker exec "$DEV_API_CONTAINER" python manage.py record_enterprise_contract \
     "$TEST_WORKSPACE_ID" --revoke-reference "$CONTRACT_REF"
   ```

## Local validation

Install the `xmlsec1` CLI (required, not an optional skipped test), then run:

```bash
uv run pytest -q tests/test_saml_assertions.py tests/test_workspace_saml_configuration.py \
  tests/test_saml_workspace_login.py tests/test_next_mfa.py tests/test_next_google_login.py
```

For the PostgreSQL-only race test, set a **disposable** PostgreSQL
`DATABASE_URL` (never dev/production or a shared database) and run the same
suite. SQLite skips this one row-lock test; the PostgreSQL path verifies that
two simultaneous ACS submissions create exactly one handoff.

The isolated Django API tests use genuinely signed SAML responses and verify
the login flow up to workspace-confined token admission. Hosted CI and the
Django runtime image install distro-maintained XMLSec. A deployed test IdP,
a verified Team plan or approved Custom agreement and live dev browser verification remain explicit
acceptance prerequisites before claiming deployed SSO readiness.

### Company email domain discovery

A workspace owner with a recent locally verified MFA dashboard session and an
active Team plan or approved Custom agreement can configure one exact company email domain after
the IdP settings and signing certificate are valid. In Workspace & Team →
Enterprise SAML SSO, enter the domain (for example, `company.com`) and request a
DNS proof. Add the **exact** displayed TXT value at
`_hookstride-sso.company.com`, then select Verify DNS record within 24 hours.

The verifier queries the deployment's recursive DNS resolver for that absolute
TXT name only; it does not follow an HTTP URL or accept CNAME-delegated proof.
A bundled Public Suffix List (including private suffixes) blocks claims of public
suffixes. Wildcards, unknown suffixes, addresses and URLs are rejected. DNS proof
is not identity verification, account creation, or account linking. Only one
currently verified association can own an exact domain; pending proof reserves
nothing. Associations are bounded to 30 days, commercial authority expiry or certificate
expiry, whichever comes first; request and verify a new proof to renew.
Requesting renewal proof for the same exact domain leaves the still-current
association available until its original expiry; only successful new DNS proof
can extend that expiry. Changing domains removes the old association until the
new domain is verified.
Removing discovery, changing the IdP or its certificate, or revoking the SAML
entitlement removes access to the association. Current account and trust state are always
checked again before starting SAML.

The public SSO form accepts a work email but submits only the normalized company
domain, never its local part. Discovery does not consult user records, return
memberships, or reveal whether any employee is registered. Unavailable domains
receive the same generic response. A verified domain only selects the already
configured pinned IdP and creates the same one-time browser-correlated SAML
transaction used by the existing workspace-based endpoint. Existing persistent
NameID binding, signed SAML response, and local MFA remain mandatory; there is
no automatic membership or change to session scope. Remove a TXT record after
successful verification if desired; renewal requires a newly generated proof.
No external DNS record is provisioned by Hookstride.
