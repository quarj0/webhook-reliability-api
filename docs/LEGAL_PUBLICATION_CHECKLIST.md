# Hookstride — legal publication checklist

Updated: 3 December 2026  
Scope: `frontend-dev`. This is an implementation checklist, not a claim of
regulatory registration or a legal opinion.

## Legal pages implemented

- `/terms` — Terms of Service, account use, delivery guarantees, credentials,
  billing, retention, changes, Ghana governing law and limitations of liability.
- `/privacy` — Privacy Policy, data categories, controller/processor roles,
  uses, rights, default retention, transfers, cookies, incident notices.
- `/billing-policy` — prepaid Free/Team/Flex, metering, project isolation,
  payment verification, 14-day **unused-purchase refund request** eligibility,
  disputes, taxes and expiry.
- `/acceptable-use` — authorization, abuse, restricted content, high-risk
  applications, quota handling and enforcement.
- `/cookies` — session/MFA cookies and theme preference stored in localStorage;
  distinguishes optional third-party checkout/authentication storage.
- `/data-processing` — DPA for customer-controlled event payloads,
  security, instructions, subprocessors, transfers, incident notice,
  assistance, deletion, audits and scope.
- `/subprocessors` — third-party hosting, networking, authentication,
  email and payment categories/names.
- `/security-policy` — vulnerability-reporting channel, responsible
  testing limits, known safeguards and customer duties.

All pages are connected to the public footer and the cross-policy navigation.
The docs footer links to core policies, and billing/support flows link to
applicable rules. `frontend/scripts/audit-copy.mjs` and browser smoke tests
cover policy presence, key copy, navigation and mobile overflow.

## December release alignment

The candidate clarifies legacy Team allowance windows, verified payment
outcomes, notification credits and optional channels, self-service deletion
(where enabled), plan-specific terminal retention and checkout session storage.
Keep capability-dependent wording until staging and production activation are
verified. Confirm the actual notification refund policy, current catalog,
backup lifecycle, provider arrangements and legal operator particulars before
publishing; do not represent implementation review as legal approval.

## Facts that MUST be confirmed by the operator before public commercial launch

1. **Exact legal operator**: verify the registered personal/business/company
   legal name, registration number if applicable, and whether the service is
   offered by a Ghanaian entity or a foreign entity.
2. **Physical/postal legal address**: confirm the complete address where
   legal notices can be served. Ghana's Data Protection Act (Act 843)
   requires the name/address of the person responsible for collection
   to be disclosed in relevant circumstances; this cannot be invented.
3. **Contact**: choose a staffed public legal/privacy/security mailbox
   and confirm the support form actually delivers mail in production.
4. **Regulatory obligations**: determine whether the actual operator
   must register as a controller/processor with Ghana's Data Protection
   Commission. Do not publish a claimed registration number without proof.
   Consider other relevant jurisdictions and transfers, especially EU/UK
   users or overseas infrastructure.
5. **Pricing**: verify the deployment's actual Team and Flex plan catalog.
   The backend supports `BILLING_PLANS_JSON` overrides, so published
   prices and quotas may not match runtime prices automatically. Public
   policy text must not hardcode mutable commercial quantities. Verify
   CONTROL_DEFAULT_EVENT_QUOTA, BILLING_PLANS_JSON and actual resource
   limits against public offers and authenticated checkout before launch.
6. **Refund commitment**: the drafted public policy offers a request window
   of 14 calendar days for an UNUSED Team/credit purchase. This is a
   proposed commercial policy, not a feature currently automated in
   the application. Confirm staffing, Paystack refund permissions, and
   the ability to verify usage and adjust entitlements before rollout.
7. **Liability**: the Terms contain a proposed 12-month fees/GHS 500
   cap and customer indemnity with mandatory-right exclusions. Have
   Ghana-qualified counsel review enforceability and suitability.
8. **Retention**: confirm that `WEBHOOK_EVENT_RETENTION_DAYS`
   (30 by default), `WEBHOOK_INGRESS_RECEIPT_RETENTION_DAYS` (365
   by default), beat pruning, logging, backups and administrative
   deletion procedures match the wording.
9. **Providers**: confirm deployed infrastructure and any data processors
   not listed (Cloudflare, Contabo, Resend, Paystack, optional Google).
   Confirm actual cross-border access, processor contracts, and
   applicable transfer safeguards. Do not imply SOC 2/GDPR certification.
10. **Operational controls**: document incident contacts, customer
    notification and data-rights request procedures, legal records
    preservation, breach investigation, refund response, and dispute handling.

## Configuring verified legal operator details (Cloudflare Git deployment)

The Worker configuration accepts these optional PUBLIC build variables:

```text
HOOKSTRIDE_LEGAL_NAME=<actual contracting registered legal name>
HOOKSTRIDE_LEGAL_POSTAL_ADDRESS=<registered notice address>
HOOKSTRIDE_LEGAL_NOTICE_EMAIL=<staffed public legal/privacy email>
HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER=<verified business registration ID, if applicable>
HOOKSTRIDE_DPC_REGISTRATION_NUMBER=<verified DPC registration ID, if obtained>
```

They map to the public runtime bindings:
`NEXT_PUBLIC_HOOKSTRIDE_LEGAL_NAME`,
`NEXT_PUBLIC_HOOKSTRIDE_LEGAL_POSTAL_ADDRESS`,
`NEXT_PUBLIC_HOOKSTRIDE_LEGAL_NOTICE_EMAIL`,
`NEXT_PUBLIC_HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER`, and
`NEXT_PUBLIC_HOOKSTRIDE_DPC_REGISTRATION_NUMBER`.

Set them under the Cloudflare Git **build variables** for the isolated
`hookstride-dev` Worker and redeploy. These are intentionally PUBLIC
business particulars, never credentials. Do not confuse them with the
`HOOKSTRIDE_SESSION_SECRET` runtime secret. If no legal name is provided,
the pages display the Hookstride brand rather than inventing an entity;
if no address is provided, the pages link to a verified contact channel.
This **does not replace the legal duty to disclose actual operator details**.

## Legal and factual references

- Ghana Data Protection Commission compliance guidance:
  https://dpc.gov.gh/compliance/
- Ghana Data Protection Commission organizational duties:
  https://dpc.gov.gh/for-organisations/
- Data Protection Act, 2012 (Act 843):
  https://ghalii.org/akn/gh/act/2012/843/eng%402012-05-18
- Paystack refunds (specific payment-channel windows/fees may change):
  https://support.paystack.com/en/articles/2127106
- Cybersecurity Act, 2020 (Act 1038):
  https://ghalii.org/akn/gh/act/2020/1038/eng%402020-12-29

## No accidental production promotion

Keep legal changes on `frontend-dev` until the operator completes this
checklist, a qualified professional reviews the binding policies, tests
are green, and the intended production release is explicitly approved.
