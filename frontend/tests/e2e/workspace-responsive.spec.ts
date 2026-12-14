import { expect, test, type Page } from "@playwright/test";

// Use the shipped workspace styles without a live account or production token.
// The markup follows the actual overview sidebar, destination table and API key
// manager. The 1360x640 case reproduces the user's laptop recording.
const workspace = `
<div class="console-shell">
  <aside class="console-sidebar">
    <a class="console-brand" href="/dashboard"><span class="auth-mark">W.</span><strong>HOOKSTRIDE<small>WORKSPACE</small></strong></a>
    <button class="console-mobile-menu" type="button">Menu</button>
    <span class="side-label">WORKSPACE</span>
    <div class="sidebar-workspace"><span class="workspace-avatar">E</span><span>Example Workspace<small>Production</small></span></div>
    <nav class="console-nav is-open">
      <a href="#">Overview</a><a href="#">Destinations</a><a href="#">API keys</a>
      <a href="#">Connections</a><a href="#">Activity</a><a href="#">Authenticator</a>
      <a href="#">Control token</a><a href="#">Team</a><a href="#">Billing</a>
    </nav>
    <div class="console-sidebar-bottom"><span class="account-email">Your account</span><button>Sign out</button></div>
  </aside>
  <div class="console-content">
    <header class="console-topbar"><strong>Production</strong><div class="topbar-links"><a href="#">API docs</a><a href="#">Sign out</a></div></header>
    <main class="console-main"><div>
      <section class="console-hero"><h1>Production.</h1></section>
      <section class="dashboard-two-col">
        <div class="dashboard-destinations"><div class="workspace-panels">
          <section class="workspace-card">
            <h2>Add a destination</h2>
            <form class="workspace-form-grid">
              <label class="workspace-field">Destination name<input placeholder="Task update receiver" /></label>
              <label class="workspace-field">HTTPS webhook URL<input placeholder="https://api.example.com/webhooks/hookstride/" /></label>
              <button class="workspace-button">Add destination</button>
            </form>
          </section>
          <section class="workspace-card destination-list-section">
            <div class="workspace-card-head"><div><h2>Your destinations</h2></div><span class="workspace-badge">1 destination</span></div>
            <div class="workspace-scroll destination-list-scroll">
              <table class="workspace-table destination-table">
                <thead><tr><th>Destination</th><th>Receiving URL</th><th>Status</th><th>Actions</th></tr></thead>
                <tbody><tr class="destination-row">
                  <td data-label="Destination"><strong>Notification receiver</strong><br/><code class="workspace-muted">11111111-2222-4333-8444-555555555555</code></td>
                  <td class="workspace-url" data-label="Receiving URL">https://app.example.com/api/webhook/notifications</td>
                  <td data-label="Status"><span class="workspace-badge destination-status-badge">Active</span></td>
                  <td data-label="Actions"><div class="workspace-actions workspace-row-actions destination-actions">
                    <a class="destination-action">Delivery settings ↗</a><button class="destination-action">Pause</button>
                    <button class="destination-action destination-action-danger">Rotate secret</button>
                  </div></td>
                </tr></tbody>
              </table>
            </div>
          </section>
        </div></div>
        <section class="content-card hs-project-keys">
          <div class="card-head"><h2>API keys</h2></div>
          <form class="card-form">
            <label>Key name<input placeholder="Production API key" /></label>
            <label>Expires after<select><option>90 days</option></select></label>
            <button class="action-button">Generate API key</button>
          </form>
          <div class="item-list"><div class="list-item key-management-item">
            <span class="item-icon key-icon">⌘</span>
            <div class="item-main"><strong>Example application</strong><span class="mono">whrk_example_masked_key</span><small>Expires 30 Jan 2027 · Active</small></div>
            <div class="key-row-actions"><button class="workspace-button workspace-button-alt">Rotate</button>
              <button class="workspace-button workspace-button-alt">Revoke</button>
              <button class="workspace-button workspace-button-danger">Delete</button>
            </div>
          </div></div>
        </section>
      </section>
      <section class="integration-card"><h2>Send a test event</h2><div class="example-window">
        <pre>curl -X POST 'https://api.hookstride.com/api/v1/events/'</pre>
      </div></section>
    </div><footer class="console-footer"><span>Hookstride</span><a href="#">Browse the docs</a></footer></main>
  </div>
</div>`;

async function mountStyleFixture(page: Page, html: string) {
  // Keep the production styles from /login, but do not hydrate the login app.
  // Its React render can otherwise replace the fixture between measurements.
  await page.route("**/*", (route) =>
    route.request().resourceType() === "script" ? route.abort() : route.continue(),
  );
  await page.goto("/login");
  await page.evaluate((markup) => {
    document.body.innerHTML = markup;
  }, html);
  await expect(page.locator(".console-shell")).toBeAttached();
}

test("workspace overview stays readable on phones, tablets, short laptops and desktops", async ({
  page,
}) => {
  await mountStyleFixture(page, workspace);
  for (const [width, height] of [
    [320, 700],
    [375, 812],
    [430, 932],
    [768, 900],
    [820, 800],
    [900, 700],
    [1024, 768],
    [1280, 720],
    [1360, 640],
    [1366, 768],
    [1440, 900],
    [1680, 950],
    [1920, 1080],
  ]) {
    await page.setViewportSize({ width, height });
    const sizes = await page.evaluate(() => {
      const box = (selector: string) =>
        document.querySelector(selector)!.getBoundingClientRect();
      const destination = box(".dashboard-destinations");
      const keys = box(".hs-project-keys");
      const table = document.querySelector(".destination-table")!;
      const status = document.querySelector(
        ".destination-table th:nth-child(3)",
      )!;
      const sidebarBottom = box(".console-sidebar-bottom");
      const nav = box(".console-nav");
      const keyActions = box(".key-row-actions");
      return {
        overflow: document.documentElement.scrollWidth - innerWidth,
        destination: {
          x: destination.x,
          y: destination.y,
          width: destination.width,
          bottom: destination.bottom,
          right: destination.right,
        },
        keys: { x: keys.x, y: keys.y, right: keys.right },
        statusWidth: status.getBoundingClientRect().width,
        tableDisplay: getComputedStyle(table).display,
        keyActionsRight: keyActions.right,
        sidebarBottomY: sidebarBottom.bottom,
        navBottomY: nav.bottom,
      };
    });
    expect(
      sizes.overflow,
      `horizontal overflow at ${width}x${height}`,
    ).toBeLessThanOrEqual(3);
    if (width < 1760) {
      expect(
        Math.abs(sizes.destination.x - sizes.keys.x),
        `single column at ${width}`,
      ).toBeLessThanOrEqual(3);
      expect(
        sizes.keys.y,
        `API keys follow destinations at ${width}`,
      ).toBeGreaterThanOrEqual(sizes.destination.bottom - 2);
    } else {
      expect(
        sizes.keys.x,
        "wide desktop should show two balanced columns",
      ).toBeGreaterThanOrEqual(sizes.destination.right - 1);
    }
    if (width >= 1101 && width < 1760) {
      expect(sizes.tableDisplay, `wide table at ${width}`).toBe("table");
      expect(
        sizes.statusWidth,
        `status column must not split at ${width}`,
      ).toBeGreaterThan(70);
    }
    if (width === 1360) {
      expect(
        sizes.sidebarBottomY,
        "account controls should remain visible on a short laptop screen",
      ).toBeLessThanOrEqual(height + 1);
      expect(
        sizes.navBottomY,
        "navigation must not overlap account controls",
      ).toBeLessThanOrEqual(sizes.sidebarBottomY);
    }
  }
});

test("destinations panel keeps rounded borders in both themes and at laptop and mobile sizes", async ({
  page,
}) => {
  await mountStyleFixture(page, workspace);
  for (const [width, height] of [
    [375, 812],
    [1366, 768],
    [1920, 1080],
  ]) {
    await page.setViewportSize({ width, height });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((value) => {
        document.documentElement.dataset.theme = value;
      }, theme);
      const style = await page
        .locator(".destination-list-section")
        .evaluate((el) => {
          const css = getComputedStyle(el);
          return {
            borderWidth: css.borderTopWidth,
            borderRadius: css.borderTopLeftRadius,
            paddingLeft: css.paddingLeft,
            background: css.backgroundColor,
            shadow: css.boxShadow,
          };
        });
      expect(style.borderWidth, `${theme} border at ${width}px`).toBe("1px");
      expect(style.borderRadius, `${theme} corner at ${width}px`).toBe(
        width <= 650 ? "12px" : "15px",
      );
      expect(style.paddingLeft, `${theme} content spacing at ${width}px`).toBe(
        width <= 650 ? "14px" : "18px",
      );
      expect(
        style.background,
        `${theme} panel background at ${width}px`,
      ).not.toBe("rgba(0, 0, 0, 0)");
      expect(style.shadow, `${theme} panel shadow at ${width}px`).toBe("none");
    }
  }
});

test("public routes do not overflow at intermediate laptop widths", async ({
  page,
}) => {
  // This checks 32 full navigations; slower self-hosted Chromium needs a
  // per-test budget rather than the default 30 seconds.
  test.setTimeout(150_000);
  for (const [width, height] of [
    [360, 850],
    [768, 850],
    [900, 850],
    [1024, 850],
    [1360, 640],
    [1366, 768],
    [1440, 850],
    [1920, 850],
  ]) {
    await page.setViewportSize({ width, height });
    for (const path of ["/", "/docs", "/login", "/support"]) {
      await page.goto(path);
      const overflow = await page.evaluate(
        () =>
          Math.max(
            document.documentElement.scrollWidth,
            document.body.scrollWidth,
          ) - innerWidth,
      );
      expect(overflow, `${path} overflows at ${width}px`).toBeLessThanOrEqual(
        3,
      );
    }
  }
});


test("workspace panel stacks have a single consistent gap in both themes", async ({ page }) => {
  await mountStyleFixture(page, '<div class="console-shell"><main class="workspace-main"><div class="workspace-panels"><section class="workspace-card"><h2>Alerts</h2></section><section class="workspace-card"><h2>Recovery</h2></section><section class="workspace-card"><h2>Usage</h2></section></div></main></div>');
  for (const theme of ["light", "dark"]) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of [320, 768, 1366]) {
      await page.setViewportSize({ width, height: 768 });
      const gaps = await page.locator(".workspace-panels > .workspace-card").evaluateAll(cards =>
        cards.slice(1).map((card, index) => card.getBoundingClientRect().top - cards[index].getBoundingClientRect().bottom));
      expect(gaps).toHaveLength(2);
      for (const gap of gaps) {
        expect(gap).toBeGreaterThanOrEqual(13);
        expect(gap).toBeLessThanOrEqual(19);
      }
    }
  }
});


test("project overview activity, credentials and delete cards do not touch", async ({ page }) => {
  await mountStyleFixture(page, `
      <div class="console-shell"><main class="console-main">
        <div class="project-overview">
          <section class="content-card activity-card" id="activity"><h2>Recent activity</h2></section>
          <section class="content-card hs-project-keys" id="keys"><h2>API keys</h2></section>
          <section class="workspace-card" aria-labelledby="delete-project-heading"><h2 id="delete-project-heading">Delete project</h2></section>
        </div>
      </main></div>`);
  for (const theme of ["light", "dark"]) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of [320, 390, 768, 1366]) {
      await page.setViewportSize({ width, height: 768 });
      const gaps = await page.locator(".project-overview > section").evaluateAll(cards =>
        cards.slice(1).map((card, index) =>
          card.getBoundingClientRect().top - cards[index].getBoundingClientRect().bottom));
      expect(gaps).toHaveLength(2);
      const expected = width <= 650 ? 14 : 18;
      for (const gap of gaps) expect(Math.abs(gap - expected)).toBeLessThanOrEqual(1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 3);
    }
  }
});
