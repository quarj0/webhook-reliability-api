import { expect, test } from "@playwright/test";

// Validate the shipped dashboard CSS at desktop and mobile widths without
// requiring an authenticated production workspace.
test("destinations use neutral actions and compact responsive rows in both themes", async ({ page }) => {
  await page.goto("/login");
  const styles = await page.locator('link[rel="stylesheet"]').evaluateAll(nodes =>
    nodes.map(node => (node as HTMLLinkElement).href));
  await page.setContent(`<head>${styles.map(href => '<link rel="stylesheet" href="' + href + '">').join("")}</head>
    <body><div class="console-shell"><main class="workspace-main">
      <section class="workspace-card destination-list-section">
        <div class="workspace-card-head"><h2>Your destinations</h2><span class="destination-count">4 destinations</span></div>
        <div class="workspace-scroll destination-list-scroll"><table class="workspace-table destination-table">
          <thead><tr><th>Destination</th><th>Receiving URL</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            <tr class="destination-row">
              <td data-label="Destination"><strong>Primary receiver</strong><br><code>091cca81-c714-41da-bf7c-29a56f370c2f</code></td>
              <td class="workspace-url" data-label="Receiving URL">https://example.test/api/webhook/hookstride</td>
              <td data-label="Status"><span class="destination-status" data-active="true">Active</span></td>
              <td data-label="Actions"><div class="workspace-actions workspace-row-actions destination-actions">
                <a class="destination-action" href="/dashboard/projects/test/destinations/test/delivery">Delivery settings ↗</a>
                <button class="destination-action">Test receiver</button>
                <button class="destination-action">Edit</button>
                <button class="destination-action">Pause</button>
                <button class="destination-action destination-action-danger">Rotate secret</button>
                <button class="destination-action destination-action-danger">Delete</button>
              </div></td>
            </tr>
            <tr class="destination-row">
              <td data-label="Destination"><strong>Backup receiver</strong></td>
              <td class="workspace-url" data-label="Receiving URL">https://example.test/backup</td>
              <td data-label="Status"><span class="destination-status" data-active="false">Paused</span></td>
              <td data-label="Actions"><div class="workspace-actions workspace-row-actions destination-actions">
                <button class="destination-action">Resume</button>
              </div></td>
            </tr>
          </tbody>
        </table></div>
      </section>
    </main></div></body>`);

  const link = page.getByRole("link", { name: /Delivery settings/ });
  await expect(link).toHaveAttribute("href", /\/delivery$/);
  for (const theme of ["light", "dark"]) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of [320, 360, 390, 650, 768, 1024, 1366, 1440]) {
      await page.setViewportSize({ width, height: 768 });
      const actual = await page.evaluate(() => {
        const section = document.querySelector<HTMLElement>(".destination-list-section")!;
        const row = document.querySelector<HTMLElement>(".destination-row")!;
        const ordinary = Array.from(section.querySelectorAll<HTMLElement>(".destination-action:not(.destination-action-danger)"));
        const status = [...section.querySelectorAll<HTMLElement>(".destination-status")];
        const count = section.querySelector<HTMLElement>(".destination-count")!;
        const danger = section.querySelector<HTMLElement>(".destination-action-danger")!;
        const transparent = "rgba(0, 0, 0, 0)";
        return {
          scrollWidth: document.documentElement.scrollWidth,
          shadow: getComputedStyle(section).boxShadow,
          padding: getComputedStyle(section).paddingTop,
          cardRadius: getComputedStyle(section).borderRadius,
          rowDisplay: getComputedStyle(row).display,
          allPlain: [...ordinary, count, ...status].every(element =>
            getComputedStyle(element).backgroundColor === transparent &&
            getComputedStyle(element).boxShadow === "none"),
          statusNoWrap: status.every(element => getComputedStyle(element).whiteSpace === "nowrap"),
          color: getComputedStyle(ordinary[0]).color,
          activeColor: getComputedStyle(status[0]).color,
          pausedColor: getComputedStyle(status[1]).color,
          countColor: getComputedStyle(count).color,
          dangerColor: getComputedStyle(danger).color,
          ordinarySameColor: ordinary.every(element => getComputedStyle(element).color === getComputedStyle(ordinary[0]).color),
          minTarget: Math.min(...ordinary.map(element => element.getBoundingClientRect().height)),
        };
      });
      expect(actual.scrollWidth).toBeLessThanOrEqual(width + 3);
      expect(actual.shadow).toBe("none");
      expect(actual.padding).toBe(width <= 650 ? "12px" : "14px");
      expect(actual.cardRadius).toBe(width <= 650 ? "12px" : "15px");
      expect(actual.rowDisplay).toBe(width <= 1100 ? "block" : "table-row");
      expect(actual.allPlain).toBe(true);
      expect(actual.statusNoWrap).toBe(true);
      expect(actual.ordinarySameColor).toBe(true);
      expect(actual.color).toBe(actual.activeColor);
      expect(actual.dangerColor).toBe(actual.pausedColor);
      expect(actual.countColor).toBe(actual.pausedColor);
      expect(actual.minTarget).toBeGreaterThanOrEqual(width <= 650 ? 44 : 30);
      await expect(page.getByRole("button", { name: "Delete" })).toBeVisible();
    }
    await link.focus();
    await page.keyboard.press("Tab");
    const testReceiver = page.getByRole("button", { name: "Test receiver" });
    await expect(testReceiver).toBeFocused();
    expect(await testReceiver.evaluate(element => getComputedStyle(element).outlineWidth)).toBe("2px");
  }
});

test("destination setup uses a compact inline checkbox with a clickable label", async ({ page }) => {
  await page.goto("/login");
  const styles = await page.locator('link[rel="stylesheet"]').evaluateAll((nodes) =>
    nodes.map((node) => (node as HTMLLinkElement).href),
  );
  await page.setContent(`<head>${styles.map((href) => '<link rel="stylesheet" href="' + href + '">').join("")}</head>
    <body><main class="console-shell"><section class="workspace-card">
    <form class="workspace-form-grid">
      <label class="workspace-field"><span>Destination name</span><input name="name"></label>
      <label class="workspace-field"><span>HTTPS webhook URL</span><input name="url"></label>
      <label class="workspace-full destination-delivery-option">
        <input type="checkbox"><span>Configure delivery before creating</span>
      </label>
    </form></section></main></body>`);
  const caption = page.getByText("Configure delivery before creating", { exact: true });
  const option = page.getByRole("checkbox", { name: "Configure delivery before creating" });
  for (const theme of ["light", "dark"]) {
    await page.evaluate((v) => { document.documentElement.dataset.theme = v; }, theme);
    for (const width of [320, 390, 1366]) {
      await page.setViewportSize({ width, height: 768 });
      const a = await option.boundingBox();
      const b = await caption.boundingBox();
      expect(a).not.toBeNull();
      expect(b).not.toBeNull();
      expect(a!.width).toBe(16);
      expect(a!.height).toBe(16);
      expect(b!.x).toBeGreaterThan(a!.x + a!.width);
      expect(Math.abs((a!.y + a!.height / 2) - (b!.y + b!.height / 2))).toBeLessThan(3);
      const labelHeight = await caption.locator("..").evaluate((el) => el.getBoundingClientRect().height);
      expect(labelHeight).toBeGreaterThanOrEqual(width <= 650 ? 44 : 32);
    }
  }
  await caption.click();
  await expect(option).toBeChecked();
  await option.focus();
  await page.keyboard.press("Space");
  await expect(option).not.toBeChecked();
});
