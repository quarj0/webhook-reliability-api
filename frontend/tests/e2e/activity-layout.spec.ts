import { expect, test } from "@playwright/test";

// Verify the real workspace stylesheet at desktop and mobile widths without
// needing a production session or a live webhook event. Keep React hydration
// from replacing the markup this stylesheet-only test inserts.
test.use({ javaScriptEnabled: false });

test("delivery overview stays unboxed and failed statuses stay readable", async ({
  page,
}) => {
  await page.goto("/login");
  await page.evaluate(() => {
    document.body.innerHTML = `
      <div class="console-shell">
        <main class="workspace-main activity-explorer">
          <section class="workspace-card activity-overview">
            <h2>Delivery overview</h2>
            <dl class="event-facts activity-facts">
              <div><dt>Event ID</dt><dd>c873ae61-6675-44b9-b32a-9e6a4801f876</dd></div>
              <div><dt>Destination</dt><dd>Lodvex</dd></div>
              <div><dt>Endpoint</dt><dd>https://lodvex.example.com/api/webhook/[REDACTED]</dd></div>
              <div><dt>Origin</dt><dd>api</dd></div>
              <div><dt>Attempts</dt><dd>6</dd></div>
              <div><dt>API key</dt><dd>Not recorded</dd></div>
            </dl>
          </section>
          <div class="workspace-scroll">
            <table class="workspace-table activity-table">
              <thead><tr><th>Event</th><th>Origin</th><th>Destination</th>
                <th>Status</th><th>Attempts</th><th>Created (UTC)</th></tr></thead>
              <tbody><tr>
                <td data-label="Event">
                  <a class="activity-event-link" href="/dashboard/projects/example/events/example">
                    <strong>webhook.test</strong>
                    <code class="workspace-muted activity-id">c873ae61-6675-44b9-b32a-9e6a4801f876</code>
                  </a>
                </td>
                <td data-label="Origin">api</td>
                <td data-label="Destination">Lodvex</td>
                <td data-label="Status"><span class="activity-status status-failed">failed</span></td>
                <td data-label="Attempts">6</td>
                <td data-label="Created">1 Nov 2026, 21:37</td>
              </tr></tbody>
            </table>
          </div>
        </main>
      </div>`;
  });

  await expect(page.locator(".activity-table th")).toHaveCount(6);
  await expect(
    page.getByRole("link", { name: /webhook.test/i }),
  ).toHaveAttribute("href", /\/dashboard\/projects\/example\/events\/example$/);

  for (const width of [320, 390, 650, 768, 1024]) {
    await page.setViewportSize({ width, height: 850 });
    const layout = await page.evaluate(() => {
      const fact = document.querySelector<HTMLElement>(
        ".activity-facts > div",
      )!;
      const facts = document.querySelector<HTMLElement>(".activity-facts")!;
      const status = document.querySelector<HTMLElement>(".activity-status")!;
      const link = document.querySelector<HTMLElement>(".activity-event-link")!;
      const view = document.querySelector<HTMLElement>(".activity-overview")!;
      return {
        documentWidth: document.documentElement.scrollWidth,
        factBackground: getComputedStyle(fact).backgroundColor,
        factShadow: getComputedStyle(fact).boxShadow,
        factRadius: getComputedStyle(fact).borderRadius,
        overviewShadow: getComputedStyle(view).boxShadow,
        factColumns:
          getComputedStyle(facts).gridTemplateColumns.split(" ").length,
        statusWhiteSpace: getComputedStyle(status).whiteSpace,
        statusClipped: status.scrollWidth > status.clientWidth + 2,
        eventCursor: getComputedStyle(link).cursor,
      };
    });
    expect(layout.documentWidth).toBeLessThanOrEqual(width + 3);
    expect(layout.factBackground).toBe("rgba(0, 0, 0, 0)");
    expect(layout.factShadow).toBe("none");
    expect(layout.factRadius).toBe("0px");
    expect(layout.overviewShadow).toBe("none");
    expect(layout.statusWhiteSpace).toBe("nowrap");
    expect(layout.statusClipped).toBe(false);
    expect(layout.eventCursor).toBe("pointer");
    expect(layout.factColumns).toBe(width <= 650 ? 1 : width <= 900 ? 2 : 3);
  }

  await page.evaluate(() => {
    document.documentElement.dataset.theme = "dark";
  });
  await expect(page.locator(".activity-facts > div").first()).toBeVisible();
  const darkBackground = await page
    .locator(".activity-facts > div")
    .first()
    .evaluate((element) => getComputedStyle(element).backgroundColor);
  expect(darkBackground).toBe("rgba(0, 0, 0, 0)");
});
