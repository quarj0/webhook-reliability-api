#!/usr/bin/env node
/**
 * Text-only release copy guard. Deliberately checks actual route and component
 * source, not generated artifacts or historical Django templates.
 *
 * This catches wording regressions; it is not legal approval, accessibility
 * certification, or a substitute for browser-based editorial review.
 */
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const sourceRoot = resolve(root, "src");
const failures = [];
const routes = [];
const targets = [];

function walk(folder) {
  for (const entry of readdirSync(folder, { withFileTypes: true })) {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) {
      walk(path);
    } else if (entry.name.endsWith(".tsx")) {
      const rel = relative(root, path);
      if (rel.startsWith("src/app/") && /\/(page|layout)\.tsx$/.test(rel)) {
        routes.push(rel);
      }
      if (rel.startsWith("src/app/") || rel.startsWith("src/components/")) {
        targets.push({ path: rel, text: readFileSync(path, "utf8") });
      }
    }
  }
}
walk(join(sourceRoot, "app"));
walk(join(sourceRoot, "components"));

const obsoletePhrases = [
  /Connections are not available yet/i,
  /our public support mailbox isn.t configured yet/i,
  /additional pages will be available in the completed dashboard/i,
  /inbound gateway is being developed to accept/i,
  /Two different paths:/i,
  /Other webhook gateways also offer/i,
  /incoming provider routing is not enabled for public use/i,
  /(?:payload transformations|payload mapping) (?:is|are) not supported/i,
  /transformations that run user code and reproducing an upstream provider[\s\S]{0,80}are not supported/i,
  /Everything after <code>POST<\/code>, handled/i,
  /lorem ipsum/i,
  /under construction/i,
];
for (const target of targets) {
  for (const phrase of obsoletePhrases) {
    if (phrase.test(target.text)) {
      failures.push(target.path + ": obsolete public wording " + phrase);
    }
  }
}
function expectIncludes(path, value) {
  // JSX prose may wrap across lines without changing the rendered wording.
  const text = readFileSync(join(root, path), "utf8").replace(/\s+/g, " ");
  if (!text.includes(value.replace(/\s+/g, " "))) {
    failures.push(path + ": required customer-facing statement missing: " + value);
  }
}
expectIncludes("src/components/public-home-redesign.tsx", "asynchronous delivery");
expectIncludes("src/app/how-it-works/page.tsx", "at least once");
expectIncludes("src/app/how-it-works/page.tsx", "not exactly once");
expectIncludes("src/app/how-it-works/page.tsx", "What can Hookstride do?");
expectIncludes("src/components/public-integration-directory.tsx", "incoming connections for Stripe");
expectIncludes("src/components/public-integration-directory.tsx", "not the original request bytes");
expectIncludes("src/app/docs/page.tsx", 'id="payload-transformation"');
expectIncludes("src/components/plan-features.tsx", "Inbound & outbound webhooks");
expectIncludes("src/app/docs/page.tsx", "Receivers must handle duplicates");
expectIncludes("src/app/support/page.tsx", "Leave out passwords");
expectIncludes("src/app/privacy/page.tsx", "Privacy Policy");
expectIncludes("src/app/terms/page.tsx", "Terms of Service");
expectIncludes("src/app/terms/page.tsx", "Governing law and disputes");
expectIncludes("src/app/terms/page.tsx", "at least once");
expectIncludes("src/app/privacy/page.tsx", "30 days");
expectIncludes("src/app/privacy/page.tsx", "365-day");
expectIncludes("src/app/billing-policy/page.tsx", "14 calendar days");
expectIncludes("src/app/billing-policy/page.tsx", "Paystack");
expectIncludes("src/app/billing-policy/page.tsx", "Existing Team purchases retain the allowance window promised when purchased");
expectIncludes("src/app/billing-policy/page.tsx", "Paid notification usage requires explicit opt-in");
expectIncludes("src/app/billing-policy/page.tsx", "href=\"/pricing\"");
expectIncludes("src/app/billing-policy/page.tsx", "The GHS amount at checkout is the amount Hookstride charges.");
expectIncludes("src/app/billing-policy/page.tsx", "Your workspace entitlement determines which offers are available.");
expectIncludes("src/app/billing-policy/page.tsx", "Future offer changes do not alter the terms of completed purchases.");
const billingPolicy = readFileSync(join(root, "src/app/billing-policy/page.tsx"), "utf8").replace(/\s+/g, " ");
if (/(?:\b(?:GHS|USD|EUR)\s*\d|\$\s*\d|\b(?:1,000|10,000|25,000|50,000|100,000|250,000)\s+(?:accepted\s+)?(?:events?|event units|credits)\b)/i.test(billingPolicy)) {
  failures.push("Billing policy duplicates a catalog price or event allowance.");
}
expectIncludes("src/app/data-processing/page.tsx", "7 days on Free, 30 days on Flex and 90 days on Team");
expectIncludes("src/app/privacy/page.tsx", "Confirmed account deletion requests initiate a deletion process");
expectIncludes("src/app/privacy/page.tsx", "revokes access and removes eligible personal and workspace data");
expectIncludes("src/app/privacy/page.tsx", "7–90 days");
expectIncludes("src/app/terms/page.tsx", "Existing purchases retain their agreed metering, price and allowance window");
expectIncludes("src/app/billing-policy/page.tsx", "A held receipt is not a delivery confirmation");
expectIncludes("src/app/cookies/page.tsx", "pending handoff");
expectIncludes("src/app/subprocessors/page.tsx", "Automated support inference");
for (const path of ["src/components/public-home-redesign.tsx", "src/components/public-pricing-redesign.tsx", "src/components/pricing-plans.tsx", "src/components/pricing-workbench.tsx", "src/components/public-comparison-matrix.tsx"]) {
  const copy = readFileSync(join(root, path), "utf8").replace(/\s+/g, " ");
  if (/planned (?:pricing|features|Flex packs|packages)|advisory quotes only|current offers and available features are confirmed/i.test(copy)) {
    failures.push(path + ": development-status pricing copy");
  }
}
expectIncludes("src/app/cookies/page.tsx", "Temporary browser session storage");
expectIncludes("src/app/subprocessors/page.tsx", "Slack or custom webhook receivers");
expectIncludes("src/app/acceptable-use/page.tsx", "Prohibited content and activities");
expectIncludes("src/app/cookies/page.tsx", "Sign-in and security");
expectIncludes("src/app/cookies/page.tsx", "acknowledging it does not grant permission");
expectIncludes("src/app/data-processing/page.tsx", "Subprocessors");
expectIncludes("src/app/subprocessors/page.tsx", "Categories of service providers");
expectIncludes("src/components/cookie-notice.tsx", "Got it");
expectIncludes("src/app/docs/page.tsx", "Connect events from other services");
expectIncludes("src/app/security-policy/page.tsx", "Report a vulnerability");
expectIncludes("src/components/legal-shell.tsx", "/security-policy");
expectIncludes("src/components/legal-shell.tsx", "/data-processing");

if (routes.length < 23) failures.push("Page inventory unexpectedly shrank below 23 routes.");
if (failures.length) {
  console.error("Customer copy check failed:");
  for (const issue of failures) console.error(" - " + issue);
  process.exitCode = 1;
} else {
  console.log("Copy guard passed across " + routes.length + " page/layout modules and " +
    targets.length + " total page/component files.");
  console.log("Operator, legal, privacy, retention and live integration sign-off remain separate.");
}
