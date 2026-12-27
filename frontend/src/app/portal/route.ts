// A standalone document keeps the dashboard shell, account cookies, analytics
// and vendor metadata out of the customer experience.
export function GET(){
  return new Response(`<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Webhook preferences</title>
<link rel="icon" href="data:,">
<style>body{margin:0;background:#09090b;color:#fafafa}main{max-width:680px;margin:8vh auto;padding:16px}</style>
</head><body><main><customer-webhooks></customer-webhooks></main>
<script src="/customer-webhooks.js" defer></script></body></html>`,{
    headers:{"Content-Type":"text/html; charset=utf-8","Cache-Control":"private, no-store",
      "Referrer-Policy":"no-referrer","X-Robots-Tag":"noindex, nofollow",
      "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"},
  });
}
