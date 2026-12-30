import { expect, test } from "@playwright/test";

const toolPath = "/tools/webhook-signature-generator";
const resources = [
  ["Security model", "/security"],
  ["Compare webhook infrastructure", "/compare"],
  ["Webhook use cases", "/use-cases"],
  ["Free developer tools", "/tools"],
  ["At-least-once delivery guide", "/guides/at-least-once-delivery-and-idempotency"],
] as const;

test("Explore replaces the repeated resources block without hiding its links", async ({ page, isMobile }) => {
  await page.route("https://status.hookstride.com/**", (route) => route.abort());
  await page.goto(toolPath, { waitUntil: "domcontentloaded" });

  const navigation = page.getByRole("navigation", { name: "Main navigation" });
  const trigger = navigation.locator("summary").filter({ hasText: /^Explore$/ });
  const security = navigation.getByRole("link", { name: "Security model" });
  await expect(trigger).toBeVisible();
  await expect(security).toBeHidden();
  await expect(page.getByRole("navigation", { name: "Related resources" })).toHaveCount(0);

  await page.setViewportSize({ width: isMobile ? 320 : 1366, height: 768 });
  if (isMobile) {
    await trigger.tap();
  } else {
    await trigger.focus();
    await trigger.press("Enter");
  }
  for (const [label, href] of resources) {
    const link = navigation.getByRole("link", { name: label });
    await expect(link).toBeVisible();
    await expect(link).toHaveAttribute("href", href);
  }
  const menu = navigation.getByRole("list");
  const geometry = await menu.evaluate((element) => ({
    fits: element.getBoundingClientRect().right <= document.documentElement.clientWidth
      && element.getBoundingClientRect().left >= 0,
    position: getComputedStyle(element).position,
  }));
  expect(geometry).toEqual({ fits: true, position: isMobile ? "static" : "absolute" });
  if (isMobile) {
    expect((await security.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    await trigger.tap();
  } else {
    await page.keyboard.press("Tab");
    await expect(security).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();
  }
  await expect(security).toBeHidden();
});
