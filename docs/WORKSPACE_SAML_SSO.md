# Workspace SAML SSO (preparation checkpoint)

This change introduces only a dormant, workspace-scoped configuration draft. It
does not accept SAML assertions, issue login sessions, change existing email,
Google or MFA flows, advertise SAML in the dashboard, or enable any SSO runtime.

## Entitlement and authorization

A workspace owner may configure the draft only with a fresh, currently
MFA-verified dashboard token, active workspace and active owner membership, and
an unexpired operator-approved custom contract. Cross-workspace and management
token requests are denied. Staff do not bypass membership. Mutation locks and
rechecks the workspace-scoped membership, token, MFA enrollment and contract
row; an audit entry records the public certificate fingerprint only.

An operator may provision this dormant draft after a custom contract is
approved, using its exact expiry (not a separate self-service plan or purchase):

    python manage.py stage_workspace_saml WORKSPACE_UUID --contract-expires-at 2027-01-01T00:00:00Z
    python manage.py stage_workspace_saml WORKSPACE_UUID --revoke

The authenticated `GET/PUT /control/v2/workspaces/{workspace_id}/saml/`
read/write endpoint never permits contract or runtime activation mutations.
The PUT request accepts exactly an IdP entity URI, HTTPS SSO redirect URL,
and one currently valid PEM public X.509 signing certificate. Redirect URLs
with user info, fragments or pre-populated query parameters are rejected. It does not
fetch remote metadata or any network resource. The summary returns the
workspace ID, draft status, IdP URI/URL, SHA-256 certificate fingerprint,
expiry and `runtime_available: false`. There is no private key upload and no
raw certificate in the response or workspace audit events.

## Before login can be offered

1. Evaluate an actively maintained SAML Service Provider implementation on
   the pinned CPython 3.14.6/FIPS and deployment image, reviewing XML parser
   and XML signature security advisories. No SAML library was added for this
   draft checkpoint; do not hand-roll assertion signatures or use ordinary
   JWT/OIDC validation for SAML.
2. Use explicit per-workspace SP entity IDs and exact ACS destinations, strict
   SP-initiated request correlation, signed assertions anchored to approved
   pinned certificates, exact issuer/audience/recipient, bounded assertion
   validity and durable atomic replay protection. Disable DTD/external
   entity resolution and external metadata downloads; reject unsolicited
   responses, wrapping, ambiguous assertion selection, and oversize payloads.
3. Bind the immutable IdP subject (issuer + subject) to an explicitly
   enrolled workspace membership with independent authorization; never
   auto-link, invite, or promote from an email claim alone. Recheck active
   contract, connection, membership, identity binding and account before
   login or workspace-scoped access. A SAML-derived session must not confer
   access to other workspaces solely because the user identity matches.
4. Verify IdP redirect ownership before activation and secure certificate rotation,
   revocation, audit, account erasure,
   break-glass recovery, logout and session expiry. Verify browser flow and
   exact production/staging separation with a real isolated IdP before
   activating. No production runtime claims or feature flag are introduced
   by this checkpoint.

### Supported signed protocol profile (offline verifier)

The standalone SAML protocol verifier uses PySAML2 7.5.5 with XMLSec
(the distro-maintained OpenSSL CLI), a dependency lock, and defusedxml
DTD/entity protection. It builds metadata exclusively from the pinned
workspace certificate; it performs no remote retrieval. Current supported
profile is SP-initiated Redirect AuthnRequest and POST Response with **both**
the response and sole assertion signed using SHA-256 or stronger and exclusive
canonicalization. It requires a persistent NameID, matching issuer, exact SP
entity ID and ACS URL, exact response and bearer InResponseTo, bounded
assertion lifetime and valid timestamps, and rejects duplicate IDs and
unsafe transforms. Signature verification and XML schema processing are
delegated to PySAML2/XMLSec, with an additional narrow-profile preflight and
post-verification equality checks. The verifier emits only an in-process
subject proof, **not** a token or browser session.

Signed local IdP-style fixtures exercise XMLSec signatures and the response
library with inactive endpoints. Durable state consumption, subject binding,
session scope and deployed IdP/browser testing are still mandatory before
activation. Install the `xmlsec1` CLI to run these tests locally; hosted CI
and the Django runtime image install the packaged CLI.
