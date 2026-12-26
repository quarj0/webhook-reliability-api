import { expect, test } from "@playwright/test";

test("public footer preserves reference, community, support and all policy destinations", async ({ page, isMobile }) => {
  await page.goto("/");
  const footer = page.getByRole("navigation", { name: "Footer navigation" });
  for (const href of ["/docs/reference", "/tools", "/support", "/security", "/terms", "/privacy",
    "/billing-policy", "/acceptable-use", "/cookies", "/data-processing", "/subprocessors", "/security-policy", "/changelog",
    "https://discord.gg/G9TPsSbcrf", "https://status.hookstride.com/"]) {
    await expect(footer.locator('a[href="' + href + '"]')).toBeVisible();
  }
  for (const width of isMobile ? [320, 412] : [768, 1024, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    await expect.poll(() => footer.getByRole("link").evaluateAll(links => links.every(link => {
      const rect = link.getBoundingClientRect();
      return rect.left >= 0 && rect.right <= document.documentElement.clientWidth + 1 && (innerWidth > 767 || rect.height >= 44);
    }))).toBe(true);
    const columns = width < 640 ? 2 : width < 1280 ? 3 : 5;
    const sections = await footer.locator("section").evaluateAll(nodes => nodes.map(node => {const rect=node.getBoundingClientRect(); return {top:rect.top,left:rect.left,right:rect.right,bottom:rect.bottom};}));
    expect(sections).toHaveLength(5);
    for(let start=0;start<sections.length;start+=columns){ const row=sections.slice(start,start+columns); expect(Math.max(...row.map(x=>x.top))-Math.min(...row.map(x=>x.top))).toBeLessThan(2); for(let i=1;i<row.length;i++)expect(row[i].left).toBeGreaterThanOrEqual(row[i-1].right); if(start>0) expect(row[0].top).toBeGreaterThan(Math.max(...sections.slice(start-columns,start).map(x=>x.bottom))); }
  }
});
