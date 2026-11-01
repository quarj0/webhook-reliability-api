# Hookstride Next.js frontend — staging only

This is the replacement frontend, built with Next.js 16, React 19, TypeScript, and Tailwind CSS 4. It is intentionally isolated under frontend/ and does **not** deploy to production.

## Development

Use Node.js 22 or later. Copy .env.example to .env.local and configure HOOKSTRIDE_BACKEND_ORIGIN, HOOKSTRIDE_SESSION_SECRET (minimum 32 random characters), and NEXT_PUBLIC_LEGACY_DASHBOARD_URL. Start the existing Django backend, then run npm install and npm run dev in this directory. Frontend checks: npm run typecheck && npm run build.

The server-side Next routes proxy only explicitly allowed Django Control API endpoints. Auth tokens remain encrypted in HttpOnly cookies; never expose them via NEXT_PUBLIC_ variables, browser localStorage, or client-side JavaScript.

## Migration safety

The existing Django dashboard remains the working production interface. Django currently requires privileged workspace owners and admins to complete MFA through its secure browser dashboard; the Control API intentionally denies issuing bearer tokens to these users after email verification alone. The Next.js login shows an MFA fallback link rather than circumventing this policy. Full privileged MFA integration, destination management, billing and event monitoring parity, integration and end-to-end tests, and production smoke testing remain required before release.

Do not merge PR #32 or deploy this frontend until all of these are implemented and independently validated.
