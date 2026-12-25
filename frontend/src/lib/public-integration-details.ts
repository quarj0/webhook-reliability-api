export const fixedIntegrationDetails = {
  stripe: ["Stripe", "Payments", "Stripe-Signature", "Timestamped HMAC-SHA256", ["payment_intent.succeeded", "invoice.paid"]],
  paystack: ["Paystack", "Payments", "Provider signing header", "Endpoint signing secret; legacy HMAC-SHA512", ["charge.success"]],
  github: ["GitHub", "Developer Tools", "X-Hub-Signature-256", "HMAC-SHA256", ["push", "pull_request"]],
  shopify: ["Shopify", "Commerce", "X-Shopify-Hmac-Sha256", "Base64 HMAC-SHA256", ["orders/paid"]],
  resend: ["Resend", "Messaging & Email", "Svix-Signature", "Standard Webhooks", ["email.delivered", "email.bounced"]],
  custom: ["Custom HMAC", "Platform & custom", "X-Webhook-Signature", "Timestamped HMAC-SHA256", []],
} as const;

export const fixedIntegrationSlugs = Object.keys(fixedIntegrationDetails);
