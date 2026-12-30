import snapshot from "@/data/public-provider-catalog.json";
import brands from "@/data/provider-brands.json";
import { parsePublicSourceCatalog, type PublicSource } from "@/lib/public-source-catalog";

/** Public catalog metadata, not project availability or an entitlement grant. */
export const bundledPublicProviders = parsePublicSourceCatalog({ sources: snapshot }) ?? [];
export const providerCategoryLabels: Record<string, string> = {
  payments: "Payments", commerce: "E-commerce", developer: "Developer & cloud",
  messaging: "Messaging & email", identity: "Identity & security",
  productivity: "Productivity & CRM", platform: "Platform & AI", custom: "Custom",
};

const descriptions: Record<string, string> = {
  adyen: "Payment processing and financial services.",
  airtable: "Collaborative databases and workflow automation.",
  alchemy: "Blockchain infrastructure and on-chain activity.",
  asana: "Team projects, tasks and work management.",
  attio: "Customer relationships and CRM workflows.",
  auth0: "Identity, authentication and log streams.",
  bigcommerce: "Online stores and commerce operations.",
  bitbucket: "Git repositories, code reviews and pipelines.",
  braintree: "Online payment processing and recurring transactions.",
  buildkite: "Build pipelines and continuous integration.",
  cal_com: "Scheduling and appointment bookings.",
  calendly: "Meeting scheduling and calendar workflows.",
  chargebee: "Subscriptions, recurring billing and revenue operations.",
  checkout: "Online payments and transaction management.",
  circleci: "Continuous integration and delivery pipelines.",
  clerk: "User authentication and account management.",
  clickup: "Projects, workspaces and team collaboration.",
  cloudflare: "Cloud services, security and infrastructure notifications.",
  cloudinary: "Image, video and media management.",
  coinbase_commerce: "Cryptocurrency payment workflows.",
  contentful: "Content delivery and editorial workflows.",
  custom: "Signed webhooks from your own applications and services.",
  customer_io: "Customer messaging and engagement campaigns.",
  datadog: "Infrastructure monitoring and operational alerts.",
  digitalocean: "Cloud infrastructure and application hosting.",
  discord: "Community messaging and application interactions.",
  docusign: "Electronic signatures and agreement workflows.",
  dodo_payments: "Digital product payments and subscriptions.",
  dropbox: "File storage and collaboration.",
  dropbox_sign: "Electronic signature and document workflows.",
  elevenlabs: "Voice AI and audio generation workflows.",
  figma: "Design files, collaboration and team workflows.",
  flutterwave: "Payment collection and transaction processing.",
  freshdesk: "Customer service and support workflows.",
  front: "Shared inbox and customer communications.",
  gitbucket: "Self-hosted Git repositories and collaboration.",
  gitea: "Self-hosted Git repositories and development workflows.",
  github: "Repositories, pull requests and developer workflows.",
  gitlab: "Software development and CI/CD workflows.",
  gocardless: "Bank debit payments and collections.",
  grafana: "Observability, monitoring and alerting.",
  helpscout: "Customer support and shared inbox.",
  heroku: "Cloud application hosting and deployments.",
  hubspot: "CRM, customer records and marketing workflows.",
  intercom: "Customer messaging and support workflows.",
  jira: "Issue tracking and project management.",
  klaviyo: "Customer marketing and messaging automation.",
  launchdarkly: "Feature flags and release management.",
  lemon_squeezy: "Digital products, payments and subscriptions.",
  linear: "Product issues, projects and engineering workflows.",
  loops: "Product email and customer communication.",
  mailchimp: "Email marketing and audience management.",
  mailgun: "Transactional email and delivery workflows.",
  medusa_cloud: "Headless commerce and storefront workflows.",
  mercadopago: "Digital payments and transaction management.",
  meta_graph: "Facebook, Instagram and Messenger workflows.",
  mollie: "Online payments and financial workflows.",
  monday: "Team work management and collaboration.",
  mongodb_atlas: "Managed databases and operational monitoring.",
  monnify: "Payment collections and account transactions.",
  mux: "Video infrastructure and media workflows.",
  netlify: "Web hosting, builds and deployments.",
  notion: "Documents, workspaces and content workflows.",
  okta: "Identity management and security events.",
  openai: "AI application and model workflows.",
  paddle: "Software subscriptions and payment operations.",
  pagerduty: "Incident response and operational workflows.",
  paypal: "Online payments and transaction workflows.",
  paystack: "Payment collection, transfers and refunds.",
  persona: "Identity verification and compliance workflows.",
  plain: "Customer support and B2B messaging workflows.",
  polar: "Software monetization and subscriptions.",
  postmark: "Transactional email and delivery workflows.",
  razorpay: "Online payments and financial workflows.",
  recurly: "Subscription billing and revenue management.",
  render: "Cloud application hosting and deployments.",
  replicate: "AI inference and model workflows.",
  resend: "Developer email delivery and messaging.",
  salesforce: "Customer relationship and business workflows.",
  sanity: "Structured content and editorial workflows.",
  sendgrid: "Transactional email and messaging workflows.",
  sentry: "Application monitoring and error tracking.",
  shopify: "Storefronts, orders and commerce workflows.",
  slack: "Team messaging and collaboration workflows.",
  square: "Payments and merchant operations.",
  standard_webhooks: "Applications using the Standard Webhooks specification.",
  stripe: "Payments, invoicing and recurring billing.",
  sumsub: "Identity verification and compliance workflows.",
  supabase: "Databases, authentication and application workflows.",
  tailscale: "Private networking and infrastructure workflows.",
  telegram: "Bot and messaging workflows.",
  telnyx: "Communications and messaging infrastructure.",
  trello: "Boards, cards and team work management.",
  twilio: "Messaging, voice and communications infrastructure.",
  typeform: "Online forms, surveys and response workflows.",
  vercel: "Web application hosting and deployment workflows.",
  webflow: "Website building, CMS and publishing workflows.",
  whatsapp: "Business messaging and customer conversations.",
  woocommerce: "Online stores and order workflows.",
  workos: "Enterprise identity and directory integrations.",
  zendesk: "Customer service and support workflows.",
  zoom: "Meetings and video communication workflows.",
};

export function providerDescription(source: Pick<PublicSource, "slug" | "display_name">) {
  return Object.hasOwn(descriptions, source.slug) ? descriptions[source.slug] : `Explore source setup and webhook verification for ${source.display_name}.`;
}

export function providerCategory(category: string) {
  return Object.hasOwn(providerCategoryLabels, category) ? providerCategoryLabels[category] : category.replaceAll("_", " ");
}

export function providerBrand(slug: string) {
  const registry: Record<string, { file?: string }> = brands;
  return Object.hasOwn(registry, slug) ? registry[slug] : undefined;
}

export function canonicalProviderSlug(slug: string) {
  return slug === "custom-hmac" ? "custom" : slug;
}
