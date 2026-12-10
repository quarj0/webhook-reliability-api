import { expect, test } from "@playwright/test";

test("public delivery flow gives all three stages the same card treatment", async ({ page }) => {
  for (const theme of ["light", "dark"] as const) {
    await page.goto("/");
    if (await page.locator("html").getAttribute("data-theme") !== theme) {
      const toggle = page.getByRole("button", { name: `Switch to ${theme} mode` });
      await toggle.click();
    }

    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);

    const flow = page.getByRole("img", { name: /example delivery flow/i });
    const stages = flow.locator(".preview-event");
    await expect(stages).toHaveCount(3);
    await expect(stages.locator("small")).toHaveText(["EVENT", "QUEUE", "DESTINATION"]);
    await expect(stages.nth(2).getByText("Delivered", { exact: true })).toBeVisible();

    const style = await stages.evaluateAll((nodes) =>
      nodes.map((node) => {
        const value = getComputedStyle(node);
        return {
          radius: value.borderTopLeftRadius,
          border: value.borderTopWidth,
          borderColor: value.borderTopColor,
          padding: value.paddingInlineStart,
          background: value.backgroundColor,
          overflows: node.scrollWidth > node.clientWidth + 1,
        };
      }),
    );

    expect(style[2]).toMatchObject({ radius: "8px", border: "1px", padding: "12px", overflows: false });
    expect(style[0]).toEqual(style[2]);
    expect(style[1]).toEqual(style[2]);
  }
});

test("home makes webhook data handling, supported senders and positioning visible", async ({ page }) => {
  for (const width of [390, 1366]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/");

    const data = page.getByRole("region", { name: "Where your webhook data goes." });
    await expect(data.getByText(/Contabo-hosted infrastructure/)).toBeVisible();
    await expect(data.getByText(/Free 7 days, Flex 30 days, Team 90 days/)).toBeVisible();
    await expect(data.getByText(/exact payload deletion deadlines/)).toBeVisible();
    await expect(data.getByRole("link", { name: /retention policy/i })).toHaveAttribute("href", "/privacy");

    const providers = page.getByRole("region", { name: "Connect the services you already use." });
    for (const name of ["Stripe", "Paystack", "GitHub", "Custom HMAC"]) {
      await expect(providers.getByRole("heading", { name, exact: true })).toBeVisible();
    }
    await expect(providers.getByRole("heading", { name: "Shopify", exact: true })).toHaveCount(0);
    await expect(providers.getByText("Check Connections in your project for Shopify availability.")).toBeVisible();
    await expect(providers.getByRole("link", { name: /supported integrations/i })).toHaveAttribute("href", "/integrations");

    const compare = page.getByRole("region", { name: "Hookstride and Hookdeck Event Gateway" });
    await expect(compare.getByText(/Outpost is a separate outbound product/)).toBeVisible();
    await expect(compare.getByRole("link", { name: /compare hookstride/i })).toHaveAttribute("href", "/compare/hookdeck");
    expect(await page.locator("body").evaluate((element) => element.scrollWidth)).toBeLessThanOrEqual(width + 1);
  }
});
