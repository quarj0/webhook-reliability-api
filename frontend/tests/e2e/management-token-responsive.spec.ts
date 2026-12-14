import { expect, test } from "@playwright/test";

// Exercise the real compiled workspace CSS without an authenticated session.
// The fixture deliberately reproduces the 7-column 1024px sidebar layout from
// the Control API access screen while keeping all test data synthetic.
test("management-token table adapts to sidebar and mobile without splitting status/actions", async ({
  page,
}) => {
  await page.goto("/login");
  // Isolate the CSS fixture from late React hydration.
  const styles = await page
    .locator('link[rel="stylesheet"]')
    .evaluateAll((nodes) =>
      nodes.map((node) => (node as HTMLLinkElement).href),
    );
  await page.setContent(`<head>${styles
    .map((href) => '<link rel="stylesheet" href="' + href + '">')
    .join("")}</head><body>
      <div class="console-shell">
        <aside class="console-sidebar">
          <div class="console-brand">HOOKSTRIDE</div>
        </aside>
        <div class="console-content">
          <main class="console-main">
            <div class="workspace-main">
              <div class="workspace-panels management-token-manager">
                <section class="workspace-card management-token-create-card">
                  <div class="workspace-card-head"><h2>Generate a management token</h2></div>
                  <form class="management-token-create-form">
                    <label class="management-token-field">
                      <span class="management-token-field-label">App or purpose</span>
                      <input class="management-token-input" placeholder="e.g. GitHub Actions QA">
                    </label>
                    <label class="management-token-field">
                      <span class="management-token-field-label">Expiry</span>
                      <select class="management-token-input"><option>30 days</option></select>
                    </label>
                    <div class="workspace-actions management-token-create-actions">
                      <button type="button" class="workspace-button">Generate token →</button>
                    </div>
                  </form>
                </section>
                <section class="workspace-card management-token-history">
                  <div class="workspace-card-head">
                    <div><h2>Previously generated tokens</h2>
                      <p>Identifiers and usage history only.</p></div>
                    <span class="workspace-badge">1 shown</span>
                  </div>
                  <div class="workspace-scroll management-token-scroll" tabindex="0" role="region" aria-label="Management token history">
                    <table class="workspace-table management-token-table">
                      <thead><tr>
                        <th>App / purpose</th><th>Identifier</th><th>Created</th>
                        <th>Last used</th><th>Expires</th><th>Status</th><th>Action</th>
                      </tr></thead>
                      <tbody><tr>
                        <td data-label="App / purpose" class="management-token-name"><strong>Unlabelled management token</strong></td>
                        <td data-label="Identifier" class="management-token-identifier"><code>whrctl_ffb83fb091e8c27d_...naWU</code></td>
                        <td data-label="Created">4 Nov 2026, 08:25</td>
                        <td data-label="Last used">4 Nov 2026, 08:44</td>
                        <td data-label="Expires">4 Dec 2026, 08:25</td>
                        <td data-label="Status" class="management-token-status-cell">
                          <span class="management-token-status management-token-status-active">active</span>
                        </td>
                        <td data-label="Action" class="management-token-action">
                          <button type="button" class="workspace-button workspace-button-alt management-token-revoke">Revoke</button>
                        </td>
                      </tr></tbody>
                    </table>
                  </div>
                </section>
              </div>
            </div>
          </main>
        </div>
      </div></body>`);

  for (const width of [320, 360, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.locator(".management-token-status")).toBeVisible();
    await expect(page.locator(".management-token-revoke")).toBeVisible();
    const layout = await page.evaluate(() => {
      const status = document.querySelector<HTMLElement>(
        ".management-token-status",
      )!;
      const action = document.querySelector<HTMLElement>(
        ".management-token-revoke",
      )!;
      const row = document.querySelector<HTMLElement>(
        ".management-token-table tbody tr",
      )!;
      const history = document.querySelector<HTMLElement>(
        ".management-token-history",
      )!;
      const form = document.querySelector<HTMLElement>(
        ".management-token-create-form",
      )!;
      const scroll = document.querySelector<HTMLElement>(
        ".management-token-scroll",
      )!;
      return {
        documentWidth: document.documentElement.scrollWidth,
        statusNoWrap: getComputedStyle(status).whiteSpace === "nowrap",
        actionNoWrap: getComputedStyle(action).whiteSpace === "nowrap",
        statusClipped: status.scrollWidth > status.clientWidth + 2,
        actionClipped: action.scrollWidth > action.clientWidth + 2,
        rowMode: getComputedStyle(row).display,
        formColumns:
          getComputedStyle(form).gridTemplateColumns.split(" ").length,
        historyWidth: history.getBoundingClientRect().width,
        containerWidth: scroll.getBoundingClientRect().width,
      };
    });
    expect(
      layout.documentWidth,
      "document overflow at " + width + "px",
    ).toBeLessThanOrEqual(width + 3);
    expect(layout.statusNoWrap, "Active cannot wrap at " + width + "px").toBe(
      true,
    );
    expect(layout.actionNoWrap, "Revoke cannot wrap at " + width + "px").toBe(
      true,
    );
    expect(layout.statusClipped, "Active cannot clip at " + width + "px").toBe(
      false,
    );
    expect(layout.actionClipped, "Revoke cannot clip at " + width + "px").toBe(
      false,
    );
    expect(
      layout.historyWidth,
      "history must fit its viewport",
    ).toBeLessThanOrEqual(width + 3);
    expect(layout.containerWidth, "table region must fit").toBeLessThanOrEqual(
      width + 3,
    );
    if (width <= 1024) {
      expect(
        layout.rowMode,
        "token becomes readable card at " + width + "px",
      ).toBe("grid");
    }
    if (width <= 430) expect(layout.formColumns).toBe(1);
  }
});
