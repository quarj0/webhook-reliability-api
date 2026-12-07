import { expect, test } from "@playwright/test";

test("public footer keeps resources and policies together without overflowing", async ({ page, isMobile }) => {
  await page.route("https://status.hookstride.com/**", (route) => route.abort());
  await page.goto("/", { waitUntil: "domcontentloaded" });
  const footer = page.locator("footer.site-footer");
  const product = footer.getByRole("navigation", { name: "Product and docs" });
  const community = footer.getByRole("navigation", { name: "Support and community" });
  const policies = footer.getByRole("navigation", { name: "Policies" });

  await expect(product.getByRole("heading", { name: "Product & docs" })).toBeVisible();
  await expect(community.getByRole("heading", { name: "Support & community" })).toBeVisible();
  await expect(policies.getByRole("heading", { name: "Policies" })).toBeVisible();
  await expect(footer.getByText("Reliable webhook infrastructure for event-driven applications.")).toBeVisible();
  await expect(product.getByRole("link", { name: "Developer docs", exact: true })).toHaveAttribute("href", "/docs");
  await expect(product.getByRole("link", { name: "API reference" })).toHaveAttribute("href", "/docs/reference");
  await expect(community.getByRole("link", { name: "Discord community" })).toHaveAttribute("href", "https://discord.gg/G9TPsSbcrf");
  await expect(policies.getByRole("link")).toHaveCount(8);
  const layout = () => footer.evaluate((element, mobile) => {
    const intro = element.querySelector(".footer-intro")!.getBoundingClientRect();
    const [first, second, third] = Array.from(element.querySelectorAll("nav"), (nav) => nav.getBoundingClientRect());
    const links = Array.from(element.querySelectorAll("nav a"), (link) => link.getBoundingClientRect());
    return {
      aligned: window.innerWidth < 840
        ? Math.abs(first.top - third.top) < 2 && first.right <= third.left && first.bottom <= second.top
        : Math.abs(first.top - second.top) < 2 && Math.abs(first.top - third.top) < 2 && first.right <= second.left && second.right <= third.left,
      brandPlaced: window.innerWidth < 840 ? intro.bottom <= first.top : Math.abs(intro.top - first.top) < 2,
      fits: links.every((rect) => rect.left >= 0 && rect.right <= document.documentElement.clientWidth + 1),
      touchTargets: !mobile || links.every((rect) => rect.height >= 44),
    };
  }, isMobile);

  const widths = isMobile ? [320, 412] : [768, 1024, 1366];
  for (const width of widths) {
    await page.setViewportSize({ width, height: 768 });
    await expect.poll(layout).toEqual({ aligned: true, brandPlaced: true, fits: true, touchTargets: true });
  }
});
