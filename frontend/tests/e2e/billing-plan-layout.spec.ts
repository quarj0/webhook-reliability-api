import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

// Uses the shipped workspace styles with synthetic upgrade controls, no login
// or Paystack network requests.
test("billing upgrade rows remain unboxed and readable on phones", async ({
  page,
}) => {
  await page.goto("/login");
  // Finish app hydration before replacing the body with the isolated CSS fixture.
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => {
    document.body.innerHTML = `
      <div class="console-shell">
        <main class="workspace-main">
          <div class="workspace-plan-grid billing-plan-options">
            <article class="workspace-plan billing-plan-row">
              <div class="billing-plan-copy">
                <h3>Team</h3>
              </div>
              <div class="billing-plan-controls">
                <strong>GHS 99.00 / 30 days</strong><button class="workspace-button">Upgrade to Team →</button>
              </div>
            </article>
            <article class="workspace-plan billing-plan-row">
              <div class="billing-plan-copy">
                <h3>Flex</h3>
              </div>
              <div class="billing-plan-controls">
                <strong>GHS 30.00</strong><button class="workspace-button">Buy credits →</button>
              </div>
            </article>
          </div>
        </main>
      </div>`;
  });
  for (const width of [320, 360, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(
      page.getByRole("button", { name: "Buy credits" }),
    ).toBeVisible();
    const computed = await page.evaluate(() => {
      const row = document.querySelector<HTMLElement>(".billing-plan-row")!;
      const button = document.querySelector<HTMLElement>(
        ".billing-plan-controls .workspace-button",
      )!;
      return {
        viewportWidth: document.documentElement.scrollWidth,
        shadow: getComputedStyle(row).boxShadow,
        radius: getComputedStyle(row).borderRadius,
        background: getComputedStyle(row).backgroundColor,
        columns: getComputedStyle(row).gridTemplateColumns.split(" ").length,
        buttonClipped: button.scrollWidth > button.clientWidth + 2,
      };
    });
    expect(
      computed.viewportWidth,
      "Page overflow at " + width,
    ).toBeLessThanOrEqual(width + 3);
    expect(computed.shadow).toBe("none");
    expect(computed.radius).toBe("0px");
    expect(computed.background).toBe("rgba(0, 0, 0, 0)");
    expect(computed.buttonClipped).toBe(false);
    expect(computed.columns).toBe(width <= 700 ? 1 : 2);
  }
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "dark";
  });
  const background = await page
    .locator(".billing-plan-row")
    .first()
    .evaluate((node) => getComputedStyle(node).backgroundColor);
  expect(background).toBe("rgba(0, 0, 0, 0)");
});

// Guard actual dashboard source as well as the responsive fixture. Public pricing
// retains its plan feature lists; the authenticated view only offers checkout.
test("dashboard billing shows purchase controls without promotional plan offers", () => {
  const billing = readFileSync(new URL("../../src/components/billing-manager.tsx", import.meta.url), "utf8");
  const pricing = readFileSync(new URL("../../src/components/pricing-plans.tsx", import.meta.url), "utf8");
  expect(billing).toContain('id="plan-heading">Upgrade</h2>');
  expect(billing).not.toContain("<PlanFeatures");
  expect(billing).not.toContain("plan.description");
  expect(billing).toContain('code !== "free"');
  expect(billing).toContain("Buy credits");
  expect(billing).toContain("Renew Team");
  expect(billing).toContain("onClick={() => void checkout(code)}");
  expect(pricing).toContain("<PlanFeatures");
});
