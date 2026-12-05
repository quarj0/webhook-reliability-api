import { expect, test } from "@playwright/test";

// Uses the shipped workspace styles with synthetic pricing content, no login
// or Paystack network requests.
test("billing plan rows remain unboxed and readable on phones", async ({ page }) => {
  // This is a CSS-only fixture. Keep the shipped stylesheets, but stop the
  // login application from hydrating and replacing our synthetic document.
  await page.route("**/*", (route) =>
    route.request().resourceType() === "script" ? route.abort() : route.continue(),
  );
  await page.goto("/login");
  await page.evaluate(() => {
    document.body.innerHTML = `
      <div class="console-shell">
        <main class="workspace-main">
          <div class="workspace-plan-grid billing-plan-options">
            <article class="workspace-plan billing-plan-row">
              <div class="billing-plan-copy">
                <span class="kicker">STARTER</span>
                <h3>Free</h3>
                <p>1,000 accepted events each calendar month. No card required.</p>
              </div>
              <div class="billing-plan-controls">
                <strong>GHS 0</strong><span class="workspace-badge">Your plan</span>
              </div>
            </article>
            <article class="workspace-plan billing-plan-row">
              <div class="billing-plan-copy">
                <span class="kicker">USAGE-BASED</span>
                <h3>Flex</h3>
                <p>10,000 prepaid event credits per bundle.</p>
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
    await expect(page.getByRole("button", { name: "Buy credits" })).toBeVisible();
    const computed = await page.evaluate(() => {
      const row = document.querySelector<HTMLElement>(".billing-plan-row")!;
      const button = document.querySelector<HTMLElement>(".billing-plan-controls .workspace-button")!;
      return {
        viewportWidth: document.documentElement.scrollWidth,
        shadow: getComputedStyle(row).boxShadow,
        radius: getComputedStyle(row).borderRadius,
        background: getComputedStyle(row).backgroundColor,
        columns: getComputedStyle(row).gridTemplateColumns.split(" ").length,
        buttonClipped: button.scrollWidth > button.clientWidth + 2,
      };
    });
    expect(computed.viewportWidth, "Page overflow at " + width).toBeLessThanOrEqual(width + 3);
    expect(computed.shadow).toBe("none");
    expect(computed.radius).toBe("0px");
    expect(computed.background).toBe("rgba(0, 0, 0, 0)");
    expect(computed.buttonClipped).toBe(false);
    expect(computed.columns).toBe(width <= 700 ? 1 : 2);
  }
  await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
  const background = await page.locator(".billing-plan-row").first().evaluate(
    (node) => getComputedStyle(node).backgroundColor,
  );
  expect(background).toBe("rgba(0, 0, 0, 0)");
});
