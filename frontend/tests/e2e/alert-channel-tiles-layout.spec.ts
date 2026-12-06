import { expect, test } from "@playwright/test";

test("the six alert channels fit one phone column and two tablet or desktop columns", async ({ page }, testInfo) => {
  await page.goto("/login");
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => {
    const names = ["Email", "Webhook", "Slack", "Discord", "Microsoft Teams", "PagerDuty"];
    const kinds = ["email", "webhook", "slack", "discord", "teams", "pagerduty"];
    const rows = names.map((name, index) => `<li class="delivery-alerts-channel delivery-alerts-channel-tile">
      <div class="delivery-alerts-channel-head">
        <div class="delivery-alerts-channel-identity">${name === "PagerDuty" ? "" : `<span class="delivery-alerts-channel-icon" data-kind="${kinds[index]}" aria-hidden="true">${name === "Slack" ? '<img src="/alert-channel-icons/slack-mark.png" width="24" height="24" alt="">' : name === "Discord" ? '<img src="/alert-channel-icons/discord-clyde-white.svg" width="20" height="15" alt="">' : '<svg width="17" height="17" aria-hidden="true"><circle cx="8.5" cy="8.5" r="6" fill="none" stroke="currentColor"/></svg>'}</span>`}
          <div class="delivery-alerts-channel-label"><h3>${name === "PagerDuty" ? '<img class="delivery-alerts-pagerduty-wordmark" src="/alert-channel-icons/pagerduty-green.svg" width="98" height="20" alt="PagerDuty">' : name}</h3><p>Not connected · Off</p></div></div>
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
      const logo = page.locator('[data-kind="discord"] img');
      await expect(logo).toBeVisible();
      await expect.poll(() => logo.evaluate(element => (element as HTMLImageElement).naturalWidth)).toBe(64);
      const art = await logo.evaluate(element => {
        const image = element as HTMLImageElement;
        return {
          decoded: image.complete && image.naturalWidth === 64,
          width: image.getBoundingClientRect().width,
          height: image.getBoundingClientRect().height,
          surface: getComputedStyle(image.parentElement!).backgroundColor,
        };
      });
      expect(art).toEqual({ decoded: true, width: 20, height: 15, surface: "rgb(35, 36, 40)" });
      await expect(page.getByRole("switch", { name: "PagerDuty notifications" })).toBeVisible();
      await expect(page.getByRole("heading", { name: "PagerDuty", exact: true })).toBeVisible();
      for (const brand of [page.locator('[data-kind="slack"] img'), page.locator(".delivery-alerts-pagerduty-wordmark")]) {
        await expect.poll(() => brand.evaluate(element => (element as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
        await expect(brand).toBeVisible();
      }
      await expect(page.locator('[data-kind="teams"]')).toHaveCSS("color",
        theme === "dark" ? "rgb(169, 194, 255)" : "rgb(36, 88, 194)");
      if (width !== 360) await testInfo.attach(theme + "-" + width, {
        body: await page.screenshot({ fullPage: true }), contentType: "image/png",
      });
    }
  }
});
