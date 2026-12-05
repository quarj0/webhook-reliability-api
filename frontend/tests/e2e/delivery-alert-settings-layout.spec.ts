import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

const fixture = "<main class=\"workspace-main delivery-alerts-page\">\n  <h1>Delivery alerts</h1>\n  <div class=\"workspace-panels\">\n    <div class=\"delivery-alerts-overview\">\n      <section class=\"integration-card delivery-alerts-summary\" aria-labelledby=\"fixture-failure\">\n        <div class=\"delivery-alerts-summary-head\"><div><h2 id=\"fixture-failure\">Failure alerts</h2><p>After all delivery retries fail.</p></div>\n        <button type=\"button\" role=\"switch\" aria-label=\"Failure alerts\" aria-checked=\"true\" class=\"delivery-alerts-switch\"><span class=\"delivery-alerts-switch-track\" aria-hidden=\"true\"></span>On</button></div>\n      </section>\n      <section class=\"integration-card delivery-alerts-summary\" aria-labelledby=\"fixture-recovery\">\n        <div class=\"delivery-alerts-summary-head\"><div><h2 id=\"fixture-recovery\">Recovery alerts</h2><p>When a destination goes down or starts delivering again.</p></div>\n        <button type=\"button\" role=\"switch\" aria-label=\"Recovery alerts\" aria-checked=\"false\" class=\"delivery-alerts-switch\"><span class=\"delivery-alerts-switch-track\" aria-hidden=\"true\"></span>Off</button></div>\n      </section>\n    </div>\n    <section class=\"integration-card delivery-alerts-channels\">\n      <div class=\"delivery-alerts-summary-head\"><div><h2>Notification channels</h2><p>One channel receives failure and recovery alerts.</p></div></div>\n      <ul class=\"delivery-alerts-channel-list\">\n        <li class=\"delivery-alerts-channel\"><div><h3>Email</h3><p>Verified workspace owner</p></div><span class=\"delivery-alerts-status\" data-active=\"true\">Active</span></li>\n        <li class=\"delivery-alerts-channel\"><div><h3>Webhook</h3><p>Your own signed alert endpoint</p></div><div class=\"delivery-alerts-row-actions\"><span class=\"delivery-alerts-status\" data-active=\"false\">Off</span><button type=\"button\" class=\"workspace-button workspace-button-alt\">Connect Webhook</button></div></li>\n      </ul>\n    </section>\n    <section class=\"integration-card delivery-alerts-limits\">\n      <div class=\"delivery-alerts-summary-head\"><div><h2>Limits and usage</h2><p>Manage included notifications for this project.</p></div><span class=\"pill\">2 / hour</span></div>\n      <dl class=\"delivery-alerts-metrics\"><div><dt>Queued · 24h</dt><dd>12</dd></div><div><dt>Suppressed · 24h</dt><dd>3</dd></div></dl>\n      <fieldset class=\"delivery-alerts-limit-options\"><legend>Hourly notification limit</legend><div class=\"delivery-alerts-limit-choices\">\n        <label class=\"delivery-alerts-limit-choice\"><input type=\"radio\" name=\"fixture-limit\" class=\"delivery-alerts-radio\">1 per hour</label><label class=\"delivery-alerts-limit-choice\"><input type=\"radio\" name=\"fixture-limit\" class=\"delivery-alerts-radio\" checked>2 per hour</label><label class=\"delivery-alerts-limit-choice\"><input type=\"radio\" name=\"fixture-limit\" class=\"delivery-alerts-radio\">3 per hour</label><label class=\"delivery-alerts-limit-choice\"><input type=\"radio\" name=\"fixture-limit\" class=\"delivery-alerts-radio\">4 per hour</label><label class=\"delivery-alerts-limit-choice\"><input type=\"radio\" name=\"fixture-limit\" class=\"delivery-alerts-radio\">5 per hour</label>\n      </div></fieldset>\n      <details class=\"delivery-alerts-details\"><summary>More settings</summary><p>Shared workspace notification budget</p></details>\n    </section>\n    <section class=\"integration-card delivery-alerts-activity\"><div class=\"delivery-alerts-summary-head\"><h2>Notification activity</h2></div>\n      <dl class=\"delivery-alerts-metrics\"><div><dt>Sent</dt><dd>13</dd></div><div><dt>Queued</dt><dd>12</dd></div><div><dt>Not delivered</dt><dd>2</dd></div><div><dt>Suppressed</dt><dd>3</dd></div></dl>\n      <details class=\"delivery-alerts-details\"><summary>Hourly breakdown</summary><p>Last 24 hourly windows.</p></details>\n    </section>\n  </div>\n</main>";

test("delivery alert settings are scannable on mobile and desktop in both themes", async ({ page }, testInfo) => {
  await page.goto("/login");
  await page.waitForLoadState("networkidle");
  await page.evaluate(markup => {
    document.body.innerHTML = '<div class="console-shell">' + markup + '</div>';
  }, fixture);

  for (const theme of ["light", "dark"]) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of [320, 360, 390, 700, 768, 1024, 1366]) {
      await page.setViewportSize({ width, height: width === 1366 ? 768 : 1000 });
      await expect(page.getByRole("switch", { name: "Failure alerts" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Connect Webhook" })).toBeVisible();
      const menu = await page.locator(".delivery-alerts-overview").evaluate(el => ({
        columns: getComputedStyle(el).gridTemplateColumns.split(" ").length,
        documentWidth: document.documentElement.scrollWidth,
        cardWidth: el.getBoundingClientRect().width,
        controlHeight: el.querySelector("button")!.getBoundingClientRect().height,
        panelOverflow: Array.from(document.querySelectorAll<HTMLElement>(".delivery-alerts-page .integration-card")).some(
          card => card.scrollWidth > card.clientWidth + 2,
        ),
      }));
      expect(menu.columns, theme + " at " + width).toBe(width <= 700 ? 1 : 2);
      expect(menu.documentWidth, theme + " at " + width).toBeLessThanOrEqual(width + 2);
      expect(menu.cardWidth).toBeGreaterThan(0);
      expect(menu.panelOverflow).toBe(false);
      expect(menu.controlHeight).toBeGreaterThanOrEqual(44);
      if (width === 390 || width === 768 || width === 1366) {
        await testInfo.attach(theme + "-" + width, { body: await page.screenshot({ fullPage: true }), contentType: "image/png" });
      }
    }
  }

  await expect(page.getByText("Shared workspace notification budget")).toBeHidden();
  await page.getByText("More settings", { exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText("Shared workspace notification budget")).toBeVisible();
  await page.getByRole("radio", { name: "2 per hour" }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("radio", { name: "3 per hour" })).toBeChecked();
});

test("real alert settings use the delivery layout and preserve server-driven visibility", () => {
  const read = (name: string) => readFileSync(new URL("../../src/" + name, import.meta.url), "utf8");
  const route = read("app/dashboard/projects/[projectId]/alerts/page.tsx");
  const failure = read("components/failure-alert-settings.tsx");
  const channel = read("components/notification-channel-settings.tsx");
  const recovery = read("components/recovery-alert-settings.tsx");
  expect(route).toContain('project.role !== "owner"');
  expect(route).toContain('recovery.kind !== "unsupported"');
  expect(route).toContain('channel?.status !== 404');
  expect(failure).toContain('className="delivery-alerts-overview"');
  expect(failure).toContain('type="radio"');
  expect(channel).toContain('className="delivery-alerts-channel-list"');
  expect(channel).not.toContain('role="switch"');
  expect(recovery).toContain('aria-checked={state.enabled}');
});
