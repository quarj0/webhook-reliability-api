import { expect, test } from "@playwright/test";

// Validate the shipped dashboard CSS at desktop and mobile widths without
// requiring an authenticated production workspace.
test("destinations use compact actions and responsive rows", async ({
  page,
}) => {
  await page.goto("/login");
  // A static CSS fixture must not race the login page's late hydration.
  const styles = await page
    .locator('link[rel="stylesheet"]')
    .evaluateAll((nodes) =>
      nodes.map((node) => (node as HTMLLinkElement).href),
    );
  await page.setContent(`<head>${styles.map((href) => '<link rel="stylesheet" href="' + href + '">').join("")}</head><body>
      <div class="console-shell">
        <main class="workspace-main">
          <section class="workspace-card destination-list-section">
            <div class="workspace-card-head"><h2>Your destinations</h2></div>
            <div class="workspace-scroll destination-list-scroll">
              <table class="workspace-table destination-table">
                <thead>
                  <tr>
                    <th>Destination</th><th>Receiving URL</th>
                    <th>Status</th><th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  <tr class="destination-row">
                    <td data-label="Destination">
                      <strong>Lodvex</strong><br>
                      <code>091cca81-c714-41da-bf7c-29a56f370c2f</code>
                    </td>
                    <td class="workspace-url" data-label="Receiving URL">
                      https://lodvex.voteeasy.com/api/webhook/hookstride
                    </td>
                    <td data-label="Status">
                      <span class="workspace-badge destination-status-badge">Paused</span>
                    </td>
                    <td data-label="Actions">
                      <div class="workspace-actions workspace-row-actions destination-actions">
                        <a class="destination-action" href="/dashboard/projects/test/destinations/test/delivery">
                          Delivery settings ↗
                        </a>
                        <button class="destination-action">Resume</button>
                        <button class="destination-action destination-action-danger">Rotate secret</button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </main>
      </div></body>`);

  await expect(
    page.getByRole("link", { name: /Delivery settings/ }),
  ).toHaveAttribute("href", /\/delivery$/);
  for (const width of [320, 360, 390, 650, 768, 1024, 1280, 1440]) {
    await page.setViewportSize({ width, height: 840 });
    const actual = await page.evaluate(() => {
      const section = document.querySelector<HTMLElement>(
        ".destination-list-section",
      )!;
      const row = document.querySelector<HTMLElement>(".destination-row")!;
      const badge = document.querySelector<HTMLElement>(
        ".destination-status-badge",
      )!;
      const button = document.querySelector<HTMLElement>(
        ".destination-action",
      )!;
      return {
        scrollWidth: document.documentElement.scrollWidth,
        shadow: getComputedStyle(section).boxShadow,
        borderRadius: getComputedStyle(section).borderRadius,
        borderWidth: getComputedStyle(section).borderTopWidth,
        badgeWhiteSpace: getComputedStyle(badge).whiteSpace,
        buttonBackground: getComputedStyle(button).backgroundColor,
        buttonCursor: getComputedStyle(button).cursor,
        rowDisplay: getComputedStyle(row).display,
        statusOverflows: badge.scrollWidth > badge.clientWidth + 2,
      };
    });
    expect(actual.scrollWidth).toBeLessThanOrEqual(width + 3);
    expect(actual.shadow).toBe("none");
    expect(actual.borderRadius).toBe(width <= 650 ? "12px" : "15px");
    expect(actual.borderWidth).toBe("1px");
    expect(actual.badgeWhiteSpace).toBe("nowrap");
    expect(actual.statusOverflows).toBe(false);
    expect(actual.buttonBackground).toBe("rgba(0, 0, 0, 0)");
    expect(actual.buttonCursor).toBe("pointer");
    expect(actual.rowDisplay).toBe(width <= 1100 ? "block" : "table-row");
    await expect(
      page.getByRole("button", { name: "Rotate secret" }),
    ).toBeVisible();
  }

  await page.evaluate(() => {
    document.documentElement.dataset.theme = "dark";
  });
  await expect(page.getByRole("button", { name: "Resume" })).toBeVisible();
});
