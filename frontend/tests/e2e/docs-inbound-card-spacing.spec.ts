import { expect, test } from "@playwright/test";

test("inbound routing cards have visible spacing on desktop and mobile", async ({ page }) => {
  await page.goto("/docs#advanced-routing");
  const inbound = page.locator("#inbound-routing");
  const blocks = inbound.locator(":scope > :is(.steps, .info-card)");
  await expect(inbound.getByRole("heading", { name: "Advanced routing conditions" })).toBeVisible();
  await expect(blocks).toHaveCount(4);

  const gaps = await blocks.evaluateAll((cards) =>
    cards.slice(1).map((card, index) =>
      card.getBoundingClientRect().top - cards[index].getBoundingClientRect().bottom,
    ),
  );
  for (const gap of gaps) expect(gap).toBeGreaterThanOrEqual(12);
});
