import { expect, test } from "@playwright/test";

test("the six alert channels fit one phone column and two tablet or desktop columns", async ({ page }, testInfo) => {
  await page.goto("/login");
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => {
    const names = ["Email", "Webhook", "Slack", "Discord", "Microsoft Teams", "PagerDuty"];
    const rows = names.map((name, index) => `<li class="delivery-alerts-channel delivery-alerts-channel-tile">
      <div class="delivery-alerts-channel-head">
        <div class="delivery-alerts-channel-identity"><span class="delivery-alerts-channel-icon" aria-hidden="true">${name[0]}</span><div class="delivery-alerts-channel-label"><h3>${name}</h3><p>Not connected · Off</p></div></div>
        <button type="button" role="switch" aria-label="${name} notifications" aria-checked="${index === 0}" class="delivery-alerts-switch"><span class="delivery-alerts-switch-track" aria-hidden="true"></span></button>
      </div>
    </li>`).join("");
    document.body.innerHTML = '<div class="console-shell"><main class="workspace-main delivery-alerts-page"><div class="workspace-panels"><section class="integration-card delivery-alerts-channels"><h2>Channels</h2><ul class="delivery-alerts-channel-list delivery-alerts-tile-grid">' + rows + '</ul></section></div></main></div>';
  });
  for (const theme of ["light", "dark"]) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of [360, 390, 768, 1366]) {
      await page.setViewportSize({ width, height: 768 });
      await expect(page.getByRole("switch")).toHaveCount(6);
      const state = await page.locator(".delivery-alerts-tile-grid").evaluate(el => ({
        cols: getComputedStyle(el).gridTemplateColumns.split(" ").length,
        screen: document.documentElement.scrollWidth,
        overflow: Array.from(el.children).some(tile => tile.scrollWidth > tile.clientWidth + 2),
      }));
      expect(state.cols).toBe(width < 700 ? 1 : 2);
      expect(state.screen).toBeLessThanOrEqual(width + 2);
      expect(state.overflow).toBe(false);
      if (width !== 360) await testInfo.attach(theme + "-" + width, {
        body: await page.screenshot({ fullPage: true }), contentType: "image/png",
      });
    }
  }
});
