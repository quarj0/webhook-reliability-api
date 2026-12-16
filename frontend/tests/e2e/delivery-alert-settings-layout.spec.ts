import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

const fixture = "<main class=\"workspace-main delivery-alerts-page\">\n  <h1>Delivery alerts</h1>\n  <div class=\"workspace-panels\">\n    <section class=\"integration-card delivery-alerts-rules\" aria-labelledby=\"alert-rules-heading\">\n      <div class=\"delivery-alerts-summary-head\"><h2 id=\"alert-rules-heading\">Alert rules</h2></div>\n      <section class=\"delivery-alerts-rule\" aria-labelledby=\"fixture-failure\">\n        <div class=\"delivery-alerts-summary-head delivery-alerts-rule-head\">\n          <div><h3 id=\"fixture-failure\">Failure alerts</h3><p>After all delivery retries fail.</p></div>\n          <button type=\"button\" role=\"switch\" aria-label=\"Failure alerts\" aria-checked=\"true\" class=\"delivery-alerts-switch\"><span class=\"delivery-alerts-switch-track\" aria-hidden=\"true\"></span></button>\n        </div>\n        <div class=\"delivery-alerts-rule-setting\"><span>Test your failure alert by email.</span><button type=\"button\" class=\"workspace-button workspace-button-alt\">Send test email</button></div>\n      </section>\n      <section class=\"delivery-alerts-rule\" aria-labelledby=\"fixture-recovery\">\n        <div class=\"delivery-alerts-summary-head delivery-alerts-rule-head\">\n          <h3 id=\"fixture-recovery\">Recovery alerts</h3>\n          <button type=\"button\" role=\"switch\" aria-label=\"Recovery alerts\" aria-checked=\"false\" class=\"delivery-alerts-switch\"><span class=\"delivery-alerts-switch-track\" aria-hidden=\"true\"></span></button>\n        </div>\n      </section>\n      <fieldset class=\"delivery-alerts-limit-options\">\n        <legend>Included alerts per hour</legend><p>Shared cap · resets hourly in UTC</p>\n        <div class=\"delivery-alerts-limit-choices\"><label class=\"delivery-alerts-limit-choice\"><input class=\"delivery-alerts-radio\" type=\"radio\" name=\"fixture-cap\" aria-label=\"1 per hour\">1</label><label class=\"delivery-alerts-limit-choice\"><input class=\"delivery-alerts-radio\" type=\"radio\" name=\"fixture-cap\" aria-label=\"2 per hour\" checked>2</label><label class=\"delivery-alerts-limit-choice\"><input class=\"delivery-alerts-radio\" type=\"radio\" name=\"fixture-cap\" aria-label=\"3 per hour\">3</label><label class=\"delivery-alerts-limit-choice\"><input class=\"delivery-alerts-radio\" type=\"radio\" name=\"fixture-cap\" aria-label=\"4 per hour\">4</label><label class=\"delivery-alerts-limit-choice\"><input class=\"delivery-alerts-radio\" type=\"radio\" name=\"fixture-cap\" aria-label=\"5 per hour\">5</label></div>\n      </fieldset>\n    </section>\n    <section class=\"integration-card delivery-alerts-channels\">\n      <div class=\"delivery-alerts-summary-head\"><div><h2>Notification channels</h2><p>One channel receives failure and recovery alerts.</p></div></div>\n      <ul class=\"delivery-alerts-channel-list\">\n        <li class=\"delivery-alerts-channel\"><div><h3>Email</h3><p>Verified workspace owner</p></div><span class=\"delivery-alerts-status\" data-active=\"true\">Active</span></li>\n        <li class=\"delivery-alerts-channel\"><div><h3>Webhook</h3><p>Your own signed alert endpoint</p></div><div class=\"delivery-alerts-row-actions\"><span class=\"delivery-alerts-status\" data-active=\"false\">Off</span><button type=\"button\" class=\"workspace-button workspace-button-alt\">Connect Webhook</button></div></li>\n      </ul>\n    </section>\n    <details class=\"integration-card delivery-alerts-more\"><summary>Usage and more settings</summary><p>Shared workspace notification budget</p></details>\n    <section class=\"integration-card delivery-alerts-activity\"><div class=\"delivery-alerts-summary-head\"><h2>Notification activity</h2></div>\n      <dl class=\"delivery-alerts-metrics\"><div><dt>Sent</dt><dd>13</dd></div><div><dt>Queued</dt><dd>12</dd></div><div><dt>Not delivered</dt><dd>2</dd></div><div><dt>Suppressed</dt><dd>3</dd></div></dl>\n      <details class=\"delivery-alerts-details\"><summary>Hourly breakdown</summary><p>Last 24 hourly windows.</p></details>\n    </section>\n  </div>\n</main>";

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
      const menu = await page.locator(".delivery-alerts-rules").evaluate(el => ({
        rules: el.querySelectorAll('[role="switch"]').length,
        cap: el.querySelectorAll('input[type="radio"]').length,
        beforeChannels: el.getBoundingClientRect().bottom <= document.querySelector(".delivery-alerts-channels")!.getBoundingClientRect().top,
        documentWidth: document.documentElement.scrollWidth,
        cardWidth: el.getBoundingClientRect().width,
        controlHeight: el.querySelector("button")!.getBoundingClientRect().height,
        panelOverflow: Array.from(document.querySelectorAll<HTMLElement>(".delivery-alerts-page .integration-card")).some(
          card => card.scrollWidth > card.clientWidth + 2,
        ),
      }));
      expect(menu.rules).toBe(2);
      expect(menu.cap).toBe(5);
      expect(menu.beforeChannels).toBe(true);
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
  await page.getByText("Usage and more settings", { exact: true }).focus();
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
  expect(route).toContain('recoveryKind={recovery.kind}');
  const channelFallback = route.match(/channelSettings=\{channel\?\.status === 404 \? \(([\s\S]*?)\) : \(/)?.[1];
  expect(channelFallback).toContain('Additional notification channels are unavailable');
  expect(channelFallback).not.toContain('NotificationChannelSettings');
  expect(route).toContain('<NotificationChannelSettings projectId={projectId}');
  expect(failure).toContain('className="integration-card delivery-alerts-rules"');
  expect(failure).toContain('type="radio"');
  expect(failure).toContain('disabled={!editable || busy || limitUnknown}');
  expect(failure).toContain('aria-label="Notification channel settings" disabled={!editable}');
  expect(failure).toContain('free && editable');
  expect(channel).toContain('className="delivery-alerts-channel-list"');
  expect(channel).not.toContain('role="switch"');
  expect(recovery).toContain('aria-checked={state.enabled}');
});
