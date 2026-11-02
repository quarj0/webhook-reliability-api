# Hookstride Next.js frontend — staging only

This is the replacement frontend, built with Next.js 16, React 19, TypeScript, and Tailwind CSS 4. It is intentionally isolated under frontend/ and does **not** deploy to production.

## Development

Use Node.js 22 or later. Copy .env.example to .env.local and configure HOOKSTRIDE_BACKEND_ORIGIN, HOOKSTRIDE_SESSION_SECRET (minimum 32 random characters), and NEXT_PUBLIC_LEGACY_DASHBOARD_URL. Start the existing Django backend, then run npm install and npm run dev in this directory. Frontend checks: npm run typecheck && npm run build.

The Next.js app uses explicit, project-scoped Django Control API routes. Privileged authentication uses a short-lived MFA challenge after email verification, then enrollment/OTP or recovery-code confirmation before a control token is issued. Auth tokens remain encrypted in HttpOnly cookies; never expose them via NEXT_PUBLIC_ variables, browser localStorage, or client-side JavaScript.

## Migration safety

The existing Django dashboard remains the working production interface. The Next.js login now implements TOTP enrollment with QR/manual key, download-once recovery codes, and MFA challenge completion for privileged owners/admins. Existing legacy Control API callers still receive HTTP 403 after email verification alone; no weaker bypass is introduced. Billing/team/inbound-routing parity, cross-app integration/E2E tests, and staging smoke tests remain required before release.

Do not merge PR #32 or deploy this frontend until all of these are implemented and independently validated.
