import { expect, test } from "@playwright/test";

test("Product and Developers menus keep links discoverable by keyboard and touch", async ({ page, isMobile }) => {
  await page.setViewportSize({ width: isMobile ? 320 : 1366, height: 768 });
  await page.goto("/tools/webhook-signature-generator");
  const navigation = page.getByRole("navigation", { name: "Main navigation" });
  for (const [name, links] of [
    ["Product", [["How it works", "/how-it-works"], ["Use cases", "/use-cases"], ["Detailed comparisons", "/compare"]]],
    ["Developers", [["Documentation", "/docs"], ["API v2 Reference", "/docs/reference"], ["Developer tools", "/tools"], ["Security model", "/security"]]],
  ] as const) {
    const trigger = navigation.locator("summary").filter({ hasText: name });
    await expect(trigger).toBeVisible();
    if (isMobile) await trigger.tap();
    else { await trigger.focus(); await trigger.press("Enter"); }
    const menu = trigger.locator("..").getByRole("list");
    for (const [label, href] of links) {
      const link = menu.getByRole("link", { name: new RegExp(label, "i") });
      await expect(link).toBeVisible();
      await expect(link).toHaveAttribute("href", href);
    }
    const box = (await menu.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width + 1);
    if (isMobile) await trigger.tap();
    else { await page.keyboard.press("Escape"); await expect(trigger).toBeFocused(); }
    await expect(menu).toBeHidden();
  }
});
