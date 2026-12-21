import type { PublicSource } from '@/lib/public-source-catalog';

// Offline fallback for Testing and read-only dashboard metadata from the 102-source dev catalog.
// This snapshot does not enable source creation or verification.
// Values are [backend slug, dashboard name, verification method].
export const NATIVE_SOURCE_GROUPS = [
  { label: "Payments", providers: [
    ["adyen","Adyen","hmacsignature · HMAC-SHA256"],
    ["braintree","Braintree","Native verification unavailable"],
    ["chargebee","Chargebee","Authorization · Shared secret"],
    ["checkout","Checkout.com","Cko-Signature · Hmac body"],
    ["coinbase_commerce","Coinbase Commerce","X-CC-Webhook-Signature · HMAC-SHA256"],
    ["dodo_payments","Dodo Payments","Webhook-Signature · Standard Webhooks"],
    ["flutterwave","Flutterwave","Verif-Hash · Shared secret"],
    ["gocardless","GoCardless","Webhook-Signature · Hmac body"],
    ["lemon_squeezy","Lemon Squeezy","X-Signature · HMAC-SHA256"],
    ["mercadopago","Mercado Pago","x-signature · HMAC-SHA256"],
    ["mollie","Mollie","X-Mollie-Signature · HMAC-SHA256"],
    ["monnify","Monnify","monnify-signature · Hmac body"],
    ["paddle","Paddle","Paddle-Signature · HMAC-SHA256"],
    ["paypal","PayPal","PAYPAL-TRANSMISSION-SIG · RSA signature"],
    ["paystack","Paystack","X-Paystack-Signature · HMAC-SHA512"],
    ["polar","Polar","Webhook-Signature · Standard Webhooks"],
    ["razorpay","Razorpay","X-Razorpay-Signature · HMAC-SHA256"],
    ["recurly","Recurly","recurly-signature · Recurly signature"],
    ["square","Square","X-Square-HmacSha256-Signature · HMAC-SHA256"],
    ["stripe","Stripe","Stripe-Signature · HMAC-SHA256"],
  ] },
  { label: "E-commerce", providers: [
    ["bigcommerce","BigCommerce","Webhook-Signature · Standard Webhooks"],
    ["medusa_cloud","Medusa Cloud","X-Medusa-Signature · Kv timestamp hmac"],
    ["shopify","Shopify","X-Shopify-Hmac-Sha256 · HMAC-SHA256"],
    ["woocommerce","WooCommerce","X-WC-Webhook-Signature · HMAC-SHA256"],
  ] },
  { label: "Developer & cloud", providers: [
    ["bitbucket","Bitbucket Cloud","X-Hub-Signature · HMAC-SHA256"],
    ["buildkite","Buildkite","X-Buildkite-Signature · HMAC-SHA256"],
    ["circleci","CircleCI","Circleci-Signature · HMAC-SHA256"],
    ["cloudflare","Cloudflare Notifications","cf-webhook-auth · Shared secret"],
    ["datadog","Datadog","X-Webhook-Secret · Shared secret"],
    ["digitalocean","DigitalOcean","Authorization · Shared secret"],
    ["gitbucket","GitBucket","X-Hub-Signature-256 · Hmac body"],
    ["gitea","Gitea","X-Gitea-Signature · HMAC-SHA256"],
    ["github","GitHub","X-Hub-Signature-256 · HMAC-SHA256"],
    ["gitlab","GitLab","X-Gitlab-Token · Shared secret"],
    ["grafana","Grafana Alerting","X-Grafana-Alerting-Signature · HMAC-SHA256"],
    ["heroku","Heroku","Heroku-Webhook-Hmac-SHA256 · HMAC-SHA256"],
    ["jira","Atlassian Jira Cloud","X-Hub-Signature · HMAC-SHA256"],
    ["launchdarkly","LaunchDarkly","X-LD-Signature · HMAC-SHA256"],
    ["mongodb_atlas","MongoDB Atlas","X-MMS-Signature · HMAC-SHA1"],
    ["netlify","Netlify","X-Webhook-Signature · JWS"],
    ["pagerduty","PagerDuty v3","X-PagerDuty-Signature · HMAC-SHA256"],
    ["render","Render","Webhook-Signature · Standard Webhooks"],
    ["sanity","Sanity","Sanity-Webhook-Signature · HMAC-SHA256"],
    ["sentry","Sentry","Sentry-Hook-Signature · HMAC-SHA256"],
    ["supabase","Supabase","Webhook-Signature · Standard Webhooks"],
    ["tailscale","Tailscale","Tailscale-Webhook-Signature · HMAC-SHA256"],
    ["vercel","Vercel","X-Vercel-Signature · HMAC-SHA1"],
  ] },
  { label: "Messaging", providers: [
    ["customer_io","Customer.io","X-CIO-Signature · HMAC-SHA256"],
    ["discord","Discord Interactions","X-Signature-Ed25519 · Ed25519 + timestamp"],
    ["freshdesk","Freshdesk","X-Freshdesk-Webhook-Secret · Shared secret"],
    ["front","Front","X-Front-Signature · HMAC-SHA256"],
    ["helpscout","Help Scout","X-HelpScout-Signature · HMAC-SHA1"],
    ["intercom","Intercom","X-Hub-Signature · HMAC-SHA1"],
    ["klaviyo","Klaviyo","Klaviyo-Signature · HMAC-SHA256"],
    ["loops","Loops","Webhook-Signature · Standard Webhooks"],
    ["mailchimp","Mailchimp","X-Mailchimp-Signature · HMAC-SHA256"],
    ["mailgun","Mailgun","body.signature.signature · HMAC-SHA256"],
    ["meta_graph","Meta (Facebook / Instagram / Messenger)","X-Hub-Signature-256 · HMAC-SHA256"],
    ["plain","Plain","Plain-Request-Signature · HMAC-SHA256"],
    ["postmark","Postmark","Authorization · Shared secret"],
    ["resend","Resend","Svix-Signature · Standard Webhooks"],
    ["sendgrid","Twilio SendGrid","X-Twilio-Email-Event-Webhook-Signature · ECDSA"],
    ["slack","Slack","X-Slack-Signature · HMAC-SHA256"],
    ["telegram","Telegram Bot API","X-Telegram-Bot-Api-Secret-Token · Shared secret"],
    ["telnyx","Telnyx","telnyx-signature-ed25519 · Telnyx ed25519"],
    ["twilio","Twilio","X-Twilio-Signature · HMAC-SHA1"],
    ["whatsapp","WhatsApp Business (Meta)","X-Hub-Signature-256 · HMAC-SHA256"],
    ["zendesk","Zendesk","X-Zendesk-Webhook-Signature · HMAC-SHA256"],
    ["zoom","Zoom","X-Zm-Signature · HMAC-SHA256"],
  ] },
  { label: "Identity", providers: [
    ["auth0","Auth0","Authorization · Shared secret"],
    ["clerk","Clerk","Svix-Signature · Standard Webhooks"],
    ["okta","Okta Event Hooks","Authorization · Shared secret"],
    ["persona","Persona","Persona-Signature · Persona signature"],
    ["sumsub","Sumsub","X-Payload-Digest · Sumsub digest"],
    ["workos","WorkOS","WorkOS-Signature · HMAC-SHA256"],
  ] },
  { label: "Productivity & CRM", providers: [
    ["airtable","Airtable","X-Airtable-Content-MAC · HMAC-SHA256"],
    ["asana","Asana","X-Hook-Signature · HMAC-SHA256"],
    ["attio","Attio","Attio-Signature · HMAC-SHA256"],
    ["cal_com","Cal.com","X-Cal-Signature-256 · HMAC-SHA256"],
    ["calendly","Calendly","Calendly-Webhook-Signature · HMAC-SHA256"],
    ["clickup","ClickUp","X-Signature · HMAC-SHA256"],
    ["contentful","Contentful","X-Contentful-Webhook-Secret · Shared secret"],
    ["docusign","DocuSign Connect","X-Docusign-Signature-1 · HMAC-SHA256"],
    ["dropbox","Dropbox","X-Dropbox-Signature · HMAC-SHA256"],
    ["dropbox_sign","Dropbox Sign","body.event.event_hash · Dropbox sign event hash"],
    ["figma","Figma","body.passcode · Passcode"],
    ["hubspot","HubSpot","X-HubSpot-Signature-v3 · HMAC-SHA256"],
    ["linear","Linear","Linear-Signature · HMAC-SHA256"],
    ["monday","monday.com","Authorization · Jwt hs256"],
    ["notion","Notion","X-Notion-Signature · HMAC-SHA256"],
    ["salesforce","Salesforce","Authorization · Shared secret"],
    ["trello","Trello","X-Trello-Webhook · HMAC-SHA1"],
    ["typeform","Typeform","Typeform-Signature · HMAC-SHA256"],
    ["webflow","Webflow","X-Webflow-Signature · HMAC-SHA256"],
  ] },
  { label: "Platform & custom", providers: [
    ["alchemy","Alchemy","X-Alchemy-Signature · HMAC-SHA256"],
    ["cloudinary","Cloudinary","X-Cld-Signature · Cloudinary signature"],
    ["custom","Custom HMAC","X-Webhook-Signature · HMAC-SHA256"],
    ["elevenlabs","ElevenLabs","ElevenLabs-Signature · HMAC-SHA256"],
    ["mux","Mux","Mux-Signature · HMAC-SHA256"],
    ["openai","OpenAI","Webhook-Signature · Standard Webhooks"],
    ["replicate","Replicate","Webhook-Signature · Standard Webhooks"],
    ["standard_webhooks","Standard Webhooks","Webhook-Signature · Standard Webhooks"],
  ] },
] as const;

export const LIVE_SETUP_SOURCE_SLUGS: ReadonlySet<string> = new Set([
  'custom', 'github', 'paystack', 'shopify', 'stripe',
]);

export type SourceGroups = readonly {
  label: string;
  providers: readonly (readonly [slug: string, name: string, method: string])[];
}[];

const groupLabels = new Map([
  ['payments', 'Payments'], ['commerce', 'E-commerce'], ['developer', 'Developer & cloud'],
  ['messaging', 'Messaging'], ['identity', 'Identity & auth'], ['productivity', 'Productivity'],
  ['platform', 'Platform & custom'], ['custom', 'Platform & custom'],
]);

// Existing Testing records use the display name as their provider value.
const legacyNames = new Map<string, string>(NATIVE_SOURCE_GROUPS.flatMap(({ providers }) =>
  providers.map(([slug, name]) => [slug, name] as const),
));

legacyNames.set("medusa_cloud", "Medusa Cloud");
legacyNames.set("gitbucket", "GitBucket");

export function groupPublicSources(sources: PublicSource[]): SourceGroups {
  const groups = new Map<string, [string, string, string][]>();
  for (const { slug, display_name, category, scheme, signature_header, verified } of sources) {
    const label = groupLabels.get(category) ?? category.replace(/[_-]/g, ' ').replace(/^./, char => char.toUpperCase());
    const schemeLabel = scheme.replace(/[_-]/g, ' ').replace(/^./, char => char.toUpperCase());
    const providers = groups.get(label) ?? [];
    providers.push([slug, legacyNames.get(slug) ?? display_name, verified === false ? 'Native verification unavailable' : [signature_header, schemeLabel].filter(Boolean).join(' · ')]);
    groups.set(label, providers);
  }
  return [...groups].map(([label, providers]) => ({ label, providers }));
}


// Keep persisted Testing provider values stable while presenting clean labels.
const providerDisplayNames = new Map([
  ['Medusa Store (demo)', 'Medusa Store'],
  ['Medusa', 'Medusa Store'],
  ['Meta (Facebook / Instagram / Messenger)', 'Meta'],
  ['WhatsApp Business (Meta)', 'WhatsApp Business'],
]);

export function sourceProviderDisplayName(provider: string): string {
  return providerDisplayNames.get(provider) ?? provider;
}
