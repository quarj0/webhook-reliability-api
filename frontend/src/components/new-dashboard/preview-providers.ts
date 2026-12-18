// Testing-only catalog. Entries do not advertise a native production adapter.
// Keep provider display values stable for saved preview sources and events.
export const PREVIEW_PROVIDER_GROUPS = [
  { label: 'Payments', providers: ['Stripe', 'Paystack', 'PayPal', 'Paddle', 'Flutterwave', 'Adyen'] },
  { label: 'E-commerce', providers: ['Shopify', 'WooCommerce', 'BigCommerce', 'Medusa'] },
  { label: 'DevOps', providers: ['GitHub', 'GitLab', 'Linear', 'Vercel', 'Sentry', 'GitBucket'] },
  { label: 'Messaging', providers: ['Twilio', 'Slack', 'Resend', 'Postmark'] },
  { label: 'CRM', providers: ['HubSpot', 'Salesforce', 'Intercom'] },
  { label: 'Auth', providers: ['Clerk', 'Auth0'] },
  { label: 'Custom', providers: ['Custom HMAC'] },
] as const;

export const PREVIEW_PROVIDERS: readonly string[] = PREVIEW_PROVIDER_GROUPS.flatMap<string>(({ providers }) => [...providers]);

const PREVIEW_SIGNATURE_LABELS: Record<string, string> = {
  Stripe: 'Stripe-Signature (Raw HMAC-SHA256)',
  Paystack: 'x-paystack-signature (HMAC-SHA512)',
  GitHub: 'X-Hub-Signature-256',
  Shopify: 'X-Shopify-Hmac-Sha256',
  Resend: 'svix-signature (HMAC-SHA256)',
  'Custom HMAC': 'X-HookStride-Signature (HMAC-SHA256)',
};

export function previewVerification(provider: string): string {
  return Object.hasOwn(PREVIEW_SIGNATURE_LABELS, provider)
    ? PREVIEW_SIGNATURE_LABELS[provider]
    : 'Simulated verification';
}
