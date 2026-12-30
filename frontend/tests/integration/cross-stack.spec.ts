import { createHmac, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";

import { expect, test } from "@playwright/test";
import { pasteCode } from "../helpers/paste-code";

function codeFor(secret: string): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const bytes: number[] = [];
  let buffer = 0;
  let bits = 0;
  for (const character of secret.replace(/=+$/, "").toUpperCase()) {
    buffer = (buffer << 5) | alphabet.indexOf(character);
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((buffer >>> bits) & 0xff);
    }
  }
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
  const hash = createHmac("sha1", Buffer.from(bytes)).update(counter).digest();
  const offset = hash[hash.length - 1] & 0x0f;
  const value = (hash.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return value.toString().padStart(6, "0");
}

test("real Next.js and Django login, MFA, project and incoming-webhook integration", async ({
  page,
  browser,
}) => {
  test.setTimeout(150_000); // Multi-step signup, MFA, routing, billing and team checks.
  const longProject = "Staging" + "UnbrokenProjectName".repeat(5);
  await page.route("**/api/display-currency", (route) =>
    route.fulfill({
      json: {
        rates: { USD: 0.08, EUR: 0.07, updatedAt: new Date().toISOString() },
      },
    }),
  );
  const email = "integration.owner." + randomUUID() + "@example.test";
  await page.clock.install();
  await page.goto("/login?signup=1");
  await page.getByRole("textbox", { name: "Email address" }).fill(email);
  await page
    .getByRole("textbox", { name: "Workspace name" })
    .fill("Integration Workspace");
  const start = page.waitForResponse((response) =>
    response.url().includes("/api/auth/start"),
  );
  await page.getByRole("button", { name: /Send sign-in code/i }).click();
  const startResponse = await start;
  expect(startResponse.status(), await startResponse.text()).toBe(200);
  await expect(
    page.getByRole("heading", { name: "Verify your email" }),
  ).toBeVisible();
  await expect(
    page.getByText(
      `Check ${email} for a verification code to continue creating your workspace.`,
    ),
  ).toBeVisible();

  const path = process.env.HOOKSTRIDE_E2E_CODE_FILE;
  if (!path) throw new Error("HOOKSTRIDE_E2E_CODE_FILE is required in CI");
  let verification = "";
  await expect
    .poll(
      async () => {
        try {
          const message = JSON.parse(await readFile(path, "utf8")) as {
            email: string;
            code: string;
          };
          if (message.email === email) verification = message.code;
        } catch {
          /* The backend email capture has not written its first code yet. */
        }
        return verification.length;
      },
      { timeout: 15_000 },
    )
    .toBe(8);
  await pasteCode(
    page.getByRole("textbox", { name: "Digit 1 of 8" }),
    verification,
  );
  await expect(page).toHaveURL(/\/mfa/, { timeout: 15_000 });
  await expect(
    page.getByRole("heading", { name: "Set up your authenticator" }),
  ).toBeVisible();

  const key = page.locator("code");
  await expect(key).toBeVisible();
  const secret = (await key.innerText()).trim();
  await pasteCode(
    page.getByRole("textbox", { name: "Verification or recovery code" }),
    codeFor(secret),
  );
  const recoveryDialog = page.getByRole("dialog", {
    name: "Save your recovery codes",
  });
  await expect(recoveryDialog).toBeVisible();
  await expect(
    recoveryDialog.locator(".hs-secret-dialog-value"),
  ).not.toBeEmpty();
  await recoveryDialog.getByRole("button", { name: "Done" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(
    page.getByRole("heading", { name: "Integration Workspace", level: 1 }),
  ).toBeVisible();

  // Authenticated dashboard suggestions remain available once per session.
  await page.clock.runFor(16000);
  await expect(page.getByText("Do you need help?")).toBeVisible();
  await page.getByRole("button", { name: "Dismiss support suggestion" }).click();
  await expect(page.getByText("Do you need help?")).toHaveCount(0);
  await page.clock.runFor(16000);
  await expect(page.getByText("Do you need help?")).toHaveCount(0);

  const browserSession = (await page.context().cookies()).find(
    (cookie) => cookie.name === "hookstride_web_session",
  );
  expect(browserSession).toBeDefined();
  expect(browserSession?.httpOnly).toBe(true);
  expect(browserSession?.sameSite).toBe("Lax");
  expect(browserSession?.value).not.toContain("whrctl_");
  expect(browserSession!.expires).toBeGreaterThan(Date.now() / 1000);
  expect(browserSession!.expires).toBeLessThan(
    Date.now() / 1000 + 12 * 60 * 60 + 60,
  );

  // Signup already provisions a Free project. Verify the dashboard blocks a
  // second project and use the existing Support configuration approval flow.
  await expect(page.getByText(/No project slots are available in the workspaces you administer/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Add project", exact: true })).toHaveCount(0);
  const projectsResponse = await page.request.get("/api/support/projects");
  expect(projectsResponse.ok()).toBeTruthy();
  const { projects } = await projectsResponse.json() as {
    projects: Array<{ id: string; name: string }>;
  };
  expect(projects).toHaveLength(1);
  const existing = projects[0];
  const origin = new URL(page.url()).origin;
  const action = {
    project_id: existing.id,
    action: "project.configure",
    payload: { name: longProject, slug: "support-first",
      expected_name: existing.name, expected_slug: "production" },
  };
  const preview = await page.request.post("/api/support/project-actions/preview", {
    headers: { Origin: origin }, data: action,
  });
  expect(preview.status(), await preview.text()).toBe(200);
  const { approval_id } = await preview.json();
  const confirmation = await page.request.post("/api/support/project-actions/confirm", {
    headers: { Origin: origin }, data: { ...action, approval_id },
  });
  expect(confirmation.status(), await confirmation.text()).toBe(200);
  await page.goto("/dashboard");
  await expect(
    page.getByRole("heading", { name: "Integration Workspace", level: 1 }),
  ).toBeVisible();

  await page
    .getByRole("link", { name: new RegExp(longProject) })
    .first()
    .click();
  await expect(page).toHaveURL(/\/dashboard\/projects\/[a-f0-9-]{36}$/i, {
    timeout: 20_000,
  });
  await expect(page.getByRole("heading", { name: longProject })).toBeVisible();
  const projectId = new URL(page.url()).pathname.split("/").at(-1)!;
  await expect(page.locator(".hs-console-context").getByRole("link", { name: "Integration Workspace" }))
    .toHaveAttribute("href", /\/dashboard\?workspace=[a-f0-9-]{36}$/i);
  await expect(
    page.getByRole("heading", { name: "Delivery health" }),
  ).toBeVisible();
  await expect(page.getByText("Queue clear", { exact: true })).toBeVisible();
  const allowance = page.getByRole("region", { name: "Delivery usage" });
  await expect(allowance.getByText("Accepted events", { exact: true })).toBeVisible();
  await expect(allowance.getByText("Delivered webhooks", { exact: true })).toBeVisible();
  await expect(allowance.getByText("Failed deliveries", { exact: true })).toBeVisible();
  await expect(allowance.getByText(
    "Includes API events and verified incoming webhooks, even when no route matches.",
  )).toBeVisible();
  await expect(allowance).toContainText("Workspace events left");
  const accounting = allowance.getByText("How usage is counted", { exact: true });
  await expect(allowance.getByText(/Automatic retries do not count as additional events/)).toBeHidden();
  await accounting.focus();
  await page.keyboard.press("Enter");
  await expect(allowance.getByText(/Automatic retries do not count as additional events/)).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(allowance.getByText(/Automatic retries do not count as additional events/)).toBeHidden();
  await expect(allowance).toContainText("1,000");
  await expect(
    page.getByRole("heading", { name: "API keys", exact: true }),
  ).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Manage API keys in project settings →" })).toHaveAttribute("href", "/dashboard/projects/" + projectId + "/settings?tab=keys");
  await expect(
    page.getByRole("heading", { name: "Add a destination", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Send a test event", exact: true }),
  ).toHaveCount(0);
  await expect(page.getByText("INBOUND GATEWAY", { exact: true })).toHaveCount(
    0,
  );
  const projectNavigation = page.getByRole("navigation", {
    name: "Workspace navigation",
  });
  await expect(
    projectNavigation.getByRole("link", { name: /Destinations/ }),
  ).toBeVisible();
  await expect(
    projectNavigation.getByRole("link", { name: "Connections", exact: true }),
  ).toHaveAttribute("href", "/dashboard/projects/" + projectId + "/connections");
  await expect(projectNavigation.getByRole("group", { name: "Inspector", exact: true })).toBeVisible();
  expect(
    await page
      .getByRole("heading", { name: "Delivery health" })
      .evaluate((heading) => {
        const setup = document.querySelector("#keys");
        return Boolean(
          setup &&
          heading.compareDocumentPosition(setup) &
            Node.DOCUMENT_POSITION_FOLLOWING,
        );
      }),
  ).toBe(true);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((value) => {
      document.documentElement.dataset.theme = value;
    }, theme);
    for (const width of [320, 360, 390, 430, 768, 1024, 1366, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
        "Actual project overview overflow at " +
          width +
          " in " +
          theme +
          " " +
          (await page.evaluate(() =>
            Array.from(document.querySelectorAll("body *"))
              .filter((n) => {
                if (!(n instanceof HTMLElement)) return false;
                const box = n.getBoundingClientRect();
                return box.width > 0 && box.height > 0 &&
                  (box.right > innerWidth + 3 ||
                    (n.clientWidth > 0 && n.scrollWidth > n.clientWidth + 3 && getComputedStyle(n).overflowX === "visible"));
              })
              .slice(0, 25)
              .map((n) => n.tagName + "." + n.className +
                ":right=" + Math.round(n.getBoundingClientRect().right) +
                ",scroll=" + n.scrollWidth + "/" + n.clientWidth)
              .join(", "),
          )),
      ).toBeLessThanOrEqual(3);
    }
  }
  await page.setViewportSize({ width: 390, height: 844 });
  const menu = page.getByRole("button", { name: "Toggle workspace navigation" });
  await expect(projectNavigation).toBeHidden();
  await menu.click();
  await expect(menu).toHaveAttribute("aria-expanded", "true");
  await expect(projectNavigation.getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
  await expect(projectNavigation.getByRole("link", { name: "Billing" })).toBeVisible();
  await menu.click();
  await expect(projectNavigation).toBeHidden();
  await page.setViewportSize({ width: 1440, height: 1000 });
  const overviewRoute = "**/api/projects/" + projectId + "/overview";
  await page.route(overviewRoute, (route) => route.abort());
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(
    page.getByText("Updates unavailable", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText(
      "Showing the last available snapshot. Live updates are paused.",
    ),
  ).toBeVisible();
  await page.unroute(overviewRoute);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByText("Queue clear", { exact: true })).toBeVisible();

  // The actual mounted main dashboard uses a dedicated authenticated analytics read.
  const advancedPath="/api/projects/"+projectId+"/advanced-analytics";
  const denied=await page.request.get(advancedPath+"?window=7d");
  expect([403,503]).toContain(denied.status());
  const {analyticsSnapshot}=await import("../replacement-dashboard/advanced-analytics-fixture.mjs");
  await page.route("**"+advancedPath+"?window=7d",route=>route.fulfill({json:analyticsSnapshot(projectId,"7d")}));
  await page.goto("/dashboard/projects/"+projectId+"/analytics");
  const advanced=page.getByRole("region",{name:"Advanced delivery analytics"});
  await expect(advanced.getByText("Latency distribution",{exact:true})).toBeVisible();
  await expect(advanced.getByText("Retry trends",{exact:true})).toBeVisible();
  await page.unroute("**"+advancedPath+"?window=7d");
  await page.goto("/dashboard/projects/"+projectId);
  // Actual signed canonical queue read before any synthetic events are created.
  await page.goto("/dashboard/projects/"+projectId+"/dead-letter");
  const queue=page.getByRole("region",{name:"Actionable dead-letter queue"});
  await expect(queue.getByText("No unresolved failed HTTP deliveries.")).toBeVisible();
  await expect(queue.getByText("0",{exact:true})).toBeVisible();
  await expect(queue.getByRole("button",{name:/replay/i})).toHaveCount(0);
  await page.goto("/dashboard/projects/"+projectId);
  const deliveryLogs = "/dashboard/projects/" + projectId + "/events";
  await projectNavigation.getByRole("link", { name: "Analytics", exact: true }).click();
  await expect(projectNavigation.getByRole("link", { name: "Analytics", exact: true }))
    .toHaveAttribute("aria-current", "page");
  await expect(projectNavigation.locator('a[aria-current="page"]')).toHaveCount(1);
  await expect(
    page.getByRole("heading", { name: "Project delivery totals" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Delivery performance" }),
  ).toBeVisible();
  const reportingWindow = page.getByRole("navigation", {
    name: "Reporting window",
  });
  // Free includes basic analytics, while 30-day analytics requires Team.
  await expect(reportingWindow.getByRole("link", { name: "30 days" })).toHaveCount(0);
  await expect(page.getByText("Team includes 30-day analytics.")).toBeVisible();
  await reportingWindow.getByRole("link", { name: "1 day", exact: true }).click();
  await expect(
    reportingWindow.getByRole("link", { name: "1 day", exact: true }),
  ).toHaveAttribute("aria-current", "page");
  await page.goto(deliveryLogs + "?q=history-outage-fixture&page_size=10");
  await expect(
    page.getByRole("heading", { name: "Delivery inspector", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("combobox", { name: "Filter deliveries" }),
  ).toBeVisible();
  await expect(
    page.getByText("Delivery history is temporarily unavailable."),
  ).toBeVisible();
  const firstDeliverySetup = page.getByRole("link", { name: "Set up your first webhook" });
  await expect(firstDeliverySetup).toHaveCount(0);
  await expect(page.getByText("0 results", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Retry delivery logs" }).click();
  await expect(
    page.getByText("No deliveries match the selected filters."),
  ).toBeVisible();
  await expect(firstDeliverySetup).toHaveCount(0);
  await expect(page).toHaveURL(/q=history-outage-fixture/);
  await expect(
    page.getByRole("combobox", { name: "Events per page" }),
  ).toHaveValue("10");

  await page.goto(deliveryLogs);
  await expect(
    page.getByRole("heading", { name: "Delivery inspector", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("No deliveries yet. Send a test event to see it here."),
  ).toBeVisible();
  await expect(firstDeliverySetup).toBeVisible();
  const filter = page.getByRole("combobox", { name: "Filter deliveries" });
  await filter.focus();
  const filterResults = page.getByRole("listbox", {
    name: "Filter suggestions",
  });
  await expect(filterResults).toBeVisible();
  await filter.press("ArrowUp");
  await expect
    .poll(() => filterResults.evaluate((element) => element.scrollTop))
    .toBeGreaterThan(0);
  await expect(filter).toBeFocused();
  await filter.fill("stat");
  await filter.press("ArrowDown");
  await filter.press("Enter");
  await expect(filter).toHaveValue("status:");
  await filter.type("fail");
  await expect(
    page
      .getByRole("listbox", { name: "Filter suggestions" })
      .getByRole("option"),
  ).toHaveCount(1);
  await filter.press("Enter");
  await expect(page).toHaveURL(/status=failed/);
  await expect(firstDeliverySetup).toHaveCount(0);
  await page
    .getByRole("button", { name: "Remove Delivery status filter" })
    .click();
  await expect(page).not.toHaveURL(/status=failed/);
  const pageSize = page.getByRole("combobox", { name: "Events per page" });
  await expect(pageSize).toHaveValue("5");
  await expect(pageSize.getByRole("option")).toHaveText([
    "5 per page",
    "10 per page",
    "20 per page",
    "50 per page",
    "100 per page",
  ]);
  await pageSize.selectOption("10");
  await expect(page).toHaveURL(/page_size=10/);
  await expect(
    page.getByRole("button", { name: "Previous page" }),
  ).toBeDisabled();
  await expect(page.getByRole("button", { name: "Next page" })).toBeDisabled();
  await page.getByRole("button", { name: "Attempts", exact: true }).click();
  await expect(
    page.getByText("No attempts in this delivery batch."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Deliveries", exact: true }).click();
  const activityRoute = "**/api/projects/" + projectId + "/events*";
  await page.route(activityRoute, (route) =>
    route.fulfill({ status: 503, body: "Unavailable" }),
  );
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  const staleActivity = page.getByText(
    "Showing the last available activity. Live updates retry automatically.",
  );
  await expect(staleActivity).toBeVisible();
  await expect(page.getByText("No deliveries in the last available results.")).toBeVisible();
  await expect(firstDeliverySetup).toHaveCount(0);
  await page.setViewportSize({ width: 320, height: 900 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(3);
  await page.unroute(activityRoute);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(staleActivity).not.toBeVisible();
  await expect(firstDeliverySetup).toBeVisible();

  // Verify the first real result from the live client refresh replaces the setup prompt.
  await page.route(activityRoute, (route) => route.fulfill({
    json: {
      count: 1, next: null, previous: null,
      results: [{
        id: "11111111-1111-4111-8111-111111111111",
        event_type: "first.live.delivery",
        destination_name: "Fixture receiver",
        created_at: "2026-12-10T00:00:00Z",
        delivered_at: null,
        status: "pending",
        attempt_count: 0,
      }],
    },
  }));
  const beforeFirstResult = page.url();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByRole("link", { name: /first\.live\.delivery/ })).toBeVisible();
  await expect(firstDeliverySetup).toHaveCount(0);
  await expect(page).toHaveURL(beforeFirstResult);
  await page.unroute(activityRoute);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(firstDeliverySetup).toBeVisible();
  await page.setViewportSize({ width: 1440, height: 1000 });

  await expect(
    page.getByRole("button", { name: "Pause live updates" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Pause live updates" }).click();
  await expect(
    page.getByRole("button", { name: "Resume live updates" }),
  ).toBeVisible();

  const probeRoute = `**/api/projects/${projectId}/destinations/reachability`;
  const fixtureURL = "https://receiver.example.test/webhook";
  const pendingURL = "https://pending.example.test/webhook";
  const unreachableURL = "https://unreachable.example.test/webhook";
  const probed: string[] = [];
  let fixtureAttempts = 0;
  const releasePending = Promise.withResolvers<void>();
  const pendingFinished = Promise.withResolvers<void>();
  await page.route(probeRoute, async (route) => {
    const { url } = route.request().postDataJSON() as { url: string };
    probed.push(url);
    if (url === pendingURL) {
      await releasePending.promise;
      // Changing the input may already have aborted this request.
      await route.fulfill({ json: { reachable: true } }).catch(() => {});
      pendingFinished.resolve();
    } else if (url === fixtureURL && ++fixtureAttempts === 1) {
      await route.fulfill({
        status: 503,
        json: { detail: "Destination check is unavailable." },
      });
    } else {
      await route.fulfill({ json: { reachable: url === fixtureURL } });
    }
  });
  await page
    .getByRole("button", { name: "Add destination", exact: true })
    .click();
  const destinationSetup = page.getByRole("region", {
    name: "Add a destination",
  });
  await destinationSetup
    .getByRole("radio", { name: /Local development/ })
    .check();
  const localPort = destinationSetup.getByRole("textbox", {
    name: "Local port",
  });
  await expect(localPort).toHaveValue("");
  await expect(localPort).toHaveAttribute("placeholder", "8080");
  const continueToTunnel = destinationSetup.getByRole("button", { name: "Continue to tunnel URL" });
  await expect(continueToTunnel).toBeDisabled();
  for (const invalidPort of ["0", "65536", "8080.5", "abc", "100001"]) {
    await localPort.fill(invalidPort);
    await expect(localPort).toHaveAttribute("aria-invalid", "true");
    await expect(continueToTunnel).toBeDisabled();
  }
  await localPort.fill("65535");
  await expect(continueToTunnel).toBeEnabled();
  await localPort.fill("");
  const tunnelExample = destinationSetup.getByText(
    "Show optional Cloudflare Tunnel example",
  );
  await expect(tunnelExample).toHaveCount(0);
  await localPort.fill("4173");
  const tunnelCommand = destinationSetup.getByText(
    "cloudflared tunnel --url http://127.0.0.1:4173",
    {
      exact: true,
    },
  );
  await expect(tunnelCommand).toBeHidden();
  await tunnelExample.click();
  await expect(tunnelCommand).toBeVisible();
  await expect(
    destinationSetup.getByRole("textbox", { name: "HTTPS webhook URL" }),
  ).toHaveCount(0);
  await continueToTunnel.click();
  const tunnelURL = destinationSetup.getByRole("textbox", { name: "HTTPS webhook URL" });
  await expect(destinationSetup.getByRole("heading", { name: "Enter your tunnel URL" })).toBeVisible();
  await expect(destinationSetup.getByRole("radio", { name: /Local development/ })).toBeChecked();
  await expect(tunnelURL).toBeFocused();
  expect(probed).toEqual([]);
  await destinationSetup.getByRole("button", { name: "Edit local port" }).click();
  await expect(localPort).toHaveValue("4173");
  await expect(localPort).toBeFocused();
  await localPort.press("Enter");
  await expect(tunnelURL).toBeFocused();
  const addDestination = destinationSetup.getByRole("button", {
    name: "Add destination",
  });
  await page
    .getByRole("textbox", { name: "Destination name" })
    .fill("CI Receiver");
  const destinationURL = destinationSetup.getByRole("textbox", {
    name: "HTTPS webhook URL",
  });
  const reachability = destinationSetup.getByRole("status");
  await expect(addDestination).toBeDisabled();
  await expect(
    destinationSetup.getByRole("button", { name: "Check URL" }),
  ).toHaveCount(0);
  await destinationURL.fill("https://");
  await destinationURL.fill(pendingURL);
  await expect(reachability).toHaveText("Checking URL…");
  await expect(
    destinationSetup.locator(".destination-url-spinner"),
  ).toBeVisible();
  await expect.poll(() => probed).toEqual([pendingURL]);
  await destinationURL.fill(unreachableURL);
  await expect(reachability).toHaveText(
    "Hookstride could not reach this receiver.",
  );
  await expect(
    destinationSetup.locator('.destination-url-icon[data-reachable="false"]'),
  ).toBeVisible();
  releasePending.resolve();
  await pendingFinished.promise;
  await expect(addDestination).toBeDisabled();
  await destinationURL.fill(fixtureURL);
  await expect(reachability).toHaveText("Destination check is unavailable.");
  await expect(addDestination).toBeDisabled();
  await destinationSetup
    .getByRole("button", { name: "Retry reachability check" })
    .click();
  await expect(destinationURL).toHaveValue(fixtureURL);
  await expect(reachability).toHaveText("Hookstride reached this URL.");
  await expect(
    destinationSetup.locator('.destination-url-icon[data-reachable="true"]'),
  ).toBeVisible();
  await expect(addDestination).toBeEnabled();
  expect(probed).toEqual([pendingURL, unreachableURL, fixtureURL, fixtureURL]);
  await page.unroute(probeRoute);
  const [destinationResponse] = await Promise.all([
    page.waitForResponse(
      (response) =>
        response.url().includes("/api/projects/") &&
        response.url().endsWith("/destinations") &&
        response.request().method() === "POST",
      { timeout: 30_000 },
    ),
    addDestination.click(),
  ]);
  expect(destinationResponse.status(), await destinationResponse.text()).toBe(
    201,
  );
  const createdDestination = (await destinationResponse.json()) as {
    destination?: { id?: string };
    signing_secret?: string;
  };
  expect(createdDestination.destination?.id).toMatch(/^[a-f0-9-]{36}$/i);
  // Both the API contract and the production dashboard must present the
  // generated credential. Compare booleans so test failures never log secrets.
  expect(typeof createdDestination.signing_secret).toBe("string");
  expect(createdDestination.signing_secret?.length ?? 0).toBeGreaterThan(16);
  const destinationSecret = page.getByRole("dialog", {
    name: "Save your signing secret",
  });
  await expect(destinationSecret).toBeVisible({ timeout: 15_000 });
  const destinationShown = await destinationSecret
    .locator(".hs-secret-dialog-value")
    .textContent();
  expect(destinationShown?.trim() === createdDestination.signing_secret).toBe(
    true,
  );
  const contractURL = "**/api/control/projects/" + projectId + "/destinations/" +
    createdDestination.destination!.id! + "/delivery";
  // A temporary read failure must not fabricate an envelope or start a test.
  await page.route(contractURL, route => route.fulfill({
    status: 503, json: { detail: "Fixture: settings unavailable." },
  }));
  await destinationSecret.getByRole("button", { name: "Done" }).click();
  const unavailable = page.getByRole("region", { name: "Configure destination delivery" });
  await expect(unavailable.getByRole("status")).toContainText("could not be confirmed");
  await expect(page.getByRole("region", { name: "Test destination" })).toHaveCount(0);
  await page.unroute(contractURL);
  await unavailable.getByRole("button", { name: "Retry settings" }).click();
  const contract = page.getByRole("region", { name: "Delivery format & authentication" });
  await expect(contract.getByLabel("Payload format")).toHaveValue("envelope");
  // Free retains the signed envelope; transformations require Flex or Team.
  await expect(contract.getByLabel("Payload format").locator('option[value="mapped"]')).toHaveJSProperty("disabled", true);
  await expect(contract.getByLabel("Payload format").locator('option[value="raw"]')).toHaveJSProperty("disabled", true);
  await expect(contract.getByText("Flex and Team include original and mapped JSON.")).toBeVisible();
  await contract.getByLabel("Destination authorization").selectOption("bearer");
  await expect(contract.getByLabel("Receiver credential")).toHaveJSProperty("required", true);
  await contract.getByLabel("Destination authorization").selectOption("signed");
  // Keep this fixture's existing signed envelope contract for subsequent tests.
  await contract.getByLabel("Payload format").selectOption("envelope");
  const [savedContract] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith("/delivery") &&
      response.request().method() === "POST"),
    contract.getByRole("button", { name: "Save and continue to test →" }).click(),
  ]);
  expect(savedContract.status()).toBe(200);
  const confirmedContract = await savedContract.json();
  expect(confirmedContract).toMatchObject({
    endpoint: createdDestination.destination!.id,
    payload_format: "envelope", auth_mode: "signed", field_map: {},
    credential_configured: false,
  });
  const persistedContract = await page.request.get("/api/control/projects/" + projectId +
    "/destinations/" + createdDestination.destination!.id! + "/delivery");
  expect(persistedContract.status()).toBe(200);
  expect(await persistedContract.json()).toMatchObject({
    payload_format: "envelope", auth_mode: "signed", credential_configured: false,
  });
  const testDestination = page.getByRole("region", {
    name: "Test destination",
  });
  await testDestination
    .getByRole("button", { name: "Send signed test" })
    .click();
  await expect(testDestination.getByRole("status")).toContainText(
    "Test accepted for delivery.",
  );
  await expect(
    testDestination.getByRole("link", { name: "View the delivery result" }),
  ).toHaveAttribute("href", /\/events\/[a-f0-9-]{36}$/);
  const testStatusRoute = "**/api/projects/" + projectId + "/events/*";
  await page.route(testStatusRoute, (route) =>
    route.fulfill({ json: { status: "delivered" } }),
  );
  await expect(testDestination.getByRole("status")).toContainText(
    "Receiver accepted the signed test.",
  );
  await page.unroute(testStatusRoute);
  const acceptedDetail = await testDestination.getByRole("link", {
    name: "View the delivery result",
  }).getAttribute("href");
  expect(acceptedDetail).toMatch(/\/events\/[a-f0-9-]{36}$/);
  await testDestination.getByRole("button", { name: "Done" }).click();
  await page.goto(acceptedDetail!);
  const payloadPanel = page.locator(".activity-log-panel").filter({
    has: page.getByRole("heading", { name: "Event payload (redacted)", exact: true }),
  });
  await expect(payloadPanel).toBeVisible();
  const payloadDisplay = await payloadPanel.locator("pre").textContent();
  expect(payloadDisplay).toBeTruthy();
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: {
        writeText: async (text: string) => { document.body.dataset.payloadCopied = text; },
      },
    });
  });
  await payloadPanel.getByRole("button", {name: "Copy Event payload (redacted)", exact: true}).click();
  await expect.poll(() => page.evaluate(() => document.body.dataset.payloadCopied)).toBeTruthy();
  const original = await page.evaluate(() => document.body.dataset.payloadCopied);
  expect(JSON.parse(original!)).toEqual(JSON.parse(payloadDisplay!));

  // Verify durable backend persistence after a full page reload.
  await projectNavigation.getByRole("link", { name: "Destinations", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Webhook destinations" }),
  ).toBeVisible();
  await expect(page.locator("#integration-code")).toContainText(
    "https://api-dev.example.test/go/api/v1/events/",
  );
  await page.reload();
  await expect(page.getByText("CI Receiver", { exact: true })).toBeVisible();
  const destinationsList = page.getByRole("region", {
    name: "Your destinations",
  });
  const destinationIdCell = destinationsList.getByRole("cell").filter({
    hasText: fixtureURL,
  });
  await expect(destinationIdCell).toContainText(createdDestination.destination!.id!);
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: {
        writeText: async (text: string) => { document.body.dataset.endpointCopied = text; },
      },
    });
  });
  await destinationIdCell.getByRole("button", {
    name: "Copy destination endpoint ID: CI Receiver", exact: true,
  }).click();
  await expect.poll(() => page.evaluate(() => document.body.dataset.endpointCopied))
    .toBe(createdDestination.destination!.id!);

  await expect(
    destinationsList.getByRole("link", { name: /Signature verification/ }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Send a test event", exact: true }),
  ).toBeVisible();
  await expect(page.locator("#integration-code")).toContainText(
    createdDestination.destination!.id!,
  );

  const previewGoTest = "**/api/support/project-actions/preview";
  const submitGoTest =
    "**/api/projects/" +
    projectId +
    "/destinations/" +
    createdDestination.destination!.id! +
    "/go-test";
  await page.route(previewGoTest, (route) =>
    route.fulfill({ status: 409, json: { code: "GO_DELIVERY_REQUIRED" } }),
  );
  await page.route(submitGoTest, async (route) => {
    expect(await route.request().headerValue("X-Hookstride-Delivery-Key")).toBe(
      "whrk_" + "a".repeat(16) + "_" + "b".repeat(43),
    );
    await route.fulfill({
      status: 202,
      json: { id: "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa" },
    });
  });
  const goResult =
    "**/api/projects/" +
    projectId +
    "/events/aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa";
  await page.route(goResult, (route) =>
    route.fulfill({ json: { status: "delivered" } }),
  );
  await destinationsList.getByRole("button", { name: "Test receiver" }).click();
  const goDestinationTest = page.getByRole("region", {
    name: "Test destination",
  });
  await goDestinationTest
    .getByRole("button", { name: "Send signed test", exact: true })
    .click();
  await goDestinationTest
    .getByLabel("Project delivery API key")
    .fill("whrk_" + "a".repeat(16) + "_" + "b".repeat(43));
  await goDestinationTest
    .getByRole("button", { name: "Send Go signed test" })
    .click();
  await expect(goDestinationTest.getByRole("status")).toContainText(
    "Receiver accepted the signed test.",
  );
  await goDestinationTest.getByRole("button", { name: "Done" }).click();
  await page.unroute(previewGoTest);
  await page.unroute(submitGoTest);
  await page.unroute(goResult);

  // A slow write on one real destination must not freeze other rows.
  const rowFixtureBase = "/api/projects/" + projectId + "/destinations";
  const secondReceiver = await page.request.post(rowFixtureBase, {
    headers: { origin: new URL(page.url()).origin },
    data: { name: "CI Independent Receiver", url: fixtureURL },
  });
  expect(secondReceiver.status(), await secondReceiver.text()).toBe(201);
  const secondId = (await secondReceiver.json()).destination.id as string;
  await page.reload();
  const primaryRow = destinationsList.locator(".destination-row").filter({hasText: "CI Receiver"});
  const secondRow = destinationsList.locator(".destination-row").filter({hasText: "CI Independent Receiver"});
  await expect(primaryRow.getByRole("button", {name: "Pause", exact: true})).toBeEnabled();
  await expect(secondRow.getByRole("button", {name: "Pause", exact: true})).toBeEnabled();
  const rowWriteStarted = Promise.withResolvers<void>();
  const releaseRowWrite = Promise.withResolvers<void>();
  const delayedWrite = "**" + rowFixtureBase + "/" + createdDestination.destination!.id!;
  await page.route(delayedWrite, async route => {
    if (route.request().method() === "PATCH") {
      rowWriteStarted.resolve();
      await releaseRowWrite.promise;
    }
    await route.continue();
  });
  try {
    await primaryRow.getByRole("button", {name: "Pause", exact: true}).click();
    await rowWriteStarted.promise;
    await expect(primaryRow.getByRole("button", {name: "Pausing…"})).toBeDisabled();
    await expect(primaryRow.getByRole("button", {name: "Delete", exact: true})).toBeDisabled();
    await expect(secondRow.getByRole("button", {name: "Edit", exact: true})).toBeEnabled();
    await expect(secondRow.getByRole("button", {name: "Delete", exact: true})).toBeEnabled();
    await secondRow.getByRole("button", {name: "Edit", exact: true}).click();
    const independentEdit = page.getByRole("form", {name: "Edit CI Independent Receiver"});
    await expect(independentEdit.getByLabel("Destination name")).toHaveValue("CI Independent Receiver");
    await independentEdit.getByRole("button", {name: "Cancel", exact: true}).click();
    await secondRow.getByRole("button", {name: "Pause", exact: true}).click();
    await expect(secondRow.getByRole("button", {name: "Resume", exact: true})).toBeEnabled();
    await expect(primaryRow.getByRole("button", {name: "Pausing…"})).toBeDisabled();
  } finally {
    releaseRowWrite.resolve();
  }
  await expect(primaryRow.getByRole("button", {name: "Resume", exact: true})).toBeEnabled();
  await page.unroute(delayedWrite);
  await primaryRow.getByRole("button", {name: "Resume", exact: true}).click();
  await expect(primaryRow.getByRole("button", {name: "Pause", exact: true})).toBeEnabled();
  const removedReceiver = await page.request.delete(rowFixtureBase + "/" + secondId, {
    headers: {origin: new URL(page.url()).origin},
  });
  expect(removedReceiver.status()).toBe(204);
  await page.reload();
  await expect(secondRow).toHaveCount(0);

  await projectNavigation.getByRole("link", { name: "Sources", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Sources", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Manage sources", exact: true }).click();
  const providerCards = page.getByRole("group", { name: "Provider" });
  await expect(
    providerCards.getByRole("radio", { name: /Custom/ }),
  ).toBeChecked();
  await providerCards.getByRole("radio", { name: /Shopify/ }).check();
  await expect(page.getByRole("status").filter({ hasText: "Shopify setup" })).toContainText(
    "Hookstride provides the webhook URL",
  );
  await expect(page.getByRole("link", { name: "View integration requirements" })).toHaveAttribute(
    "href", "/integrations",
  );
  await expect(page.getByLabel(/Provider verification secret/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Create incoming source" })).toBeDisabled();
  await providerCards.getByRole("radio", { name: /GitHub/ }).check();
  await expect(page.getByLabel(/Provider verification secret/)).toBeVisible();
  await providerCards.getByRole("radio", { name: /Custom/ }).check();
  await page.goto("/dashboard/projects/" + projectId + "/connections/new");
  await expect(page.getByRole("heading", { name: "Create a connection" })).toBeVisible();
  const wizardProviders = page.getByRole("group", { name: "Webhook sender" });
  await expect(wizardProviders.getByRole("radio", { name: /Shopify/ })).toBeDisabled();
  await page.getByRole("textbox", { name: "Source name" }).fill("CI inbound");
  await page.getByRole("button", { name: "Continue to destination" }).click();
  const wizardDestinationApi = "**/api/projects/" + projectId + "/destinations";
  let wizardDestinationPosts = 0;
  await page.route(probeRoute, (route) => route.fulfill({ json: { reachable: true } }));
  await page.route(wizardDestinationApi, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    wizardDestinationPosts++;
    // Simulate an ambiguous gateway response, with no second fixture write.
    return route.fulfill({ status: 502, json: { detail: "Response not available" } });
  });
  await page.getByRole("button", { name: "Add a destination", exact: true }).click();
  const destinationForm = page.getByRole("region", { name: "Add a destination" });
  await destinationForm.getByRole("textbox", { name: "Destination name" }).fill("Unconfirmed receiver");
  await destinationForm.getByRole("textbox", { name: "HTTPS webhook URL" }).fill("https://webhook.example.com/uncertain");
  await destinationForm.getByRole("button", { name: /Add destination/ }).click();
  await expect(page.getByRole("alert").filter({ hasText: "This tab cannot confirm whether the destination was created" })).toBeVisible();
  await destinationForm.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("button", { name: "Add a destination", exact: true })).toHaveCount(0);
  await page.reload();
  await page.getByRole("textbox", { name: "Source name" }).fill("CI inbound");
  await page.getByRole("button", { name: "Continue to destination" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "This tab cannot confirm whether the destination was created" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Add a destination", exact: true })).toHaveCount(0);
  expect(wizardDestinationPosts).toBe(1);
  await page.unroute(wizardDestinationApi);
  await page.unroute(probeRoute);
  await page.getByRole("combobox", { name: "Destination", exact: true })
    .selectOption({ label: "CI Receiver" });
  await page.getByRole("button", { name: "Continue to routing" }).click();
  await expect(page.getByRole("heading", { name: "Confirm routing" })).toBeVisible();
  const sourceCreated = page.waitForResponse(
    (response) => response.url().endsWith("/api/control/projects/" + projectId + "/incoming/sources") &&
      response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Create connection", exact: true }).click();
  const sourceResponse = await sourceCreated;
  expect(sourceResponse.status()).toBe(201);
  const createdSource = (await sourceResponse.json()) as {
    id?: string;
    signing_secret?: string;
    default_route?: { endpoint?: string; source?: string; event_pattern?: string; is_active?: boolean };
  };
  expect(createdSource.id).toMatch(/^[a-f0-9-]{36}$/i);
  expect(createdSource.signing_secret?.length ?? 0).toBeGreaterThan(16);
  expect(createdSource.default_route).toMatchObject({
    source: createdSource.id, endpoint: createdDestination.destination!.id!,
    event_pattern: "*", is_active: true,
  });
  const connectionSecret = page.getByRole("dialog", { name: "Save the source signing secret" });
  await expect(connectionSecret).toBeVisible();
  const sourceShown = await connectionSecret.locator(".hs-secret-dialog-value").textContent();
  expect(sourceShown?.trim() === createdSource.signing_secret).toBe(true);
  await connectionSecret.getByRole("button", { name: "Done" }).click();
  const wizardTest = page.getByRole("region", { name: "Confirm a real delivery" });
  await expect(wizardTest.getByLabel("Incoming HTTPS URL value"))
    .toContainText("/ingest/v1/" + createdSource.id + "/");
  let fixtureDelivered = false;
  await page.route(activityRoute, (route) => {
    const query = new URL(route.request().url()).searchParams;
    expect(query.get("origin")).toBe("incoming");
    expect(query.get("source_id")).toBe(createdSource.id);
    expect(query.get("endpoint")).toBe(createdDestination.destination!.id!);
    return route.fulfill({ json: {
      count: 1, next: null, previous: null,
      results: [{
        id: "11111111-1111-4111-8111-111111111111",
        endpoint: createdDestination.destination!.id!,
        origin: "incoming",
        event_type: "wizard.fixture",
        destination_name: "CI Receiver",
        created_at: "2026-12-10T00:00:00Z",
        delivered_at: fixtureDelivered ? "2026-12-10T00:00:01Z" : null,
        status: fixtureDelivered ? "delivered" : "pending",
        attempt_count: fixtureDelivered ? 1 : 0,
      }],
    } });
  });
  await page.getByRole("button", { name: "Check delivery status" }).click();
  await expect(page.getByText(/Accepted for delivery, but not delivered yet/)).toBeVisible();
  fixtureDelivered = true;
  await page.getByRole("button", { name: "Check delivery status" }).click();
  await expect(page.getByText(/Delivered. The receiver accepted the webhook/)).toBeVisible();
  await page.unroute(activityRoute);

  await page.goto("/dashboard/projects/" + projectId + "/incoming");
  await expect(page.getByText("CI inbound", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("row").filter({ hasText: "CI inbound" }).filter({ hasText: "CI Receiver" }))
    .toContainText("*");

  const testStep = page.getByRole("region", { name: "Confirm a real delivery" });
  const idValue = testStep.getByLabel("Source ID value");
  const urlValue = testStep.getByLabel("Incoming HTTPS URL value");
  const routing = page.locator("#incoming-routing");
  await routing.getByRole("combobox", { name: "Source", exact: true }).selectOption(createdSource.id!);
  const routeInputs = [
    routing.getByLabel("Event pattern"),
    routing.getByLabel("Match JSON path (optional)"),
    routing.getByLabel("Match value"),
  ];
  const addRoute = routing.getByRole("button", { name: "Add event route" });
  await expect(idValue).toHaveText(createdSource.id!);
  await expect(urlValue).toContainText("/ingest/v1/" + createdSource.id + "/");
  const expectedIngest = (await urlValue.textContent())?.trim();
  await expect(testStep.getByText("Source ID:", { exact: true })).toBeVisible();
  await expect(testStep.getByText("Incoming HTTPS URL:", { exact: true })).toBeVisible();
  await expect(testStep.locator("input[readonly]")).toHaveCount(0);
  await expect(testStep.getByText(createdSource.signing_secret!, { exact: true })).toHaveCount(0);

  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: {
        writeText: async (text: string) => { document.body.dataset.incomingCopied = text; },
      },
    });
  });
  const copied = () => page.evaluate(() => document.body.dataset.incomingCopied);
  const idCopy = testStep.getByRole("button", { name: "Copy Source ID", exact: true });
  const urlCopy = testStep.getByRole("button", { name: "Copy webhook URL", exact: true });
  await expect(idCopy.locator("svg")).toHaveCount(1);
  await expect(urlCopy.locator("svg")).toHaveCount(1);
  await idCopy.focus();
  await page.keyboard.press("Enter");
  await expect.poll(copied).toBe(createdSource.id);
  await urlCopy.click();
  await expect.poll(copied).toBe(expectedIngest);
  await idCopy.click();
  await expect.poll(copied).toBe(createdSource.id);
  await urlCopy.click();
  await expect.poll(copied).toBe(expectedIngest);

  await page.setViewportSize({ width: 1366, height: 768 });
  await expect.poll(async () => {
    const controls = await Promise.all([...routeInputs, addRoute].map(item => item.boundingBox()));
    if (controls.some(item => item === null)) return Infinity;
    const bottoms = controls.flatMap(item => item ? [item.y + item.height] : []);
    return Math.max(...bottoms) - Math.min(...bottoms);
  }).toBeLessThanOrEqual(2);
  await page.setViewportSize({ width: 390, height: 844 });
  const [first, submit] = await Promise.all([routeInputs[0].boundingBox(), addRoute.boundingBox()]);
  expect(submit!.y).toBeGreaterThan(first!.y + first!.height);
  for (const panel of [routing, testStep]) {
    await expect.poll(() => panel.evaluate(el => el.scrollWidth - el.clientWidth))
      .toBeLessThanOrEqual(1);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });

  await projectNavigation.getByRole("link", { name: "Connections", exact: true }).click();
  const connectionRows = page.getByRole("region", { name: "Source to destination routes" });
  await expect(connectionRows.getByRole("link", { name: "CI inbound", exact: true })).toBeVisible();
  await connectionRows.getByRole("link", { name: "CI inbound", exact: true }).click();
  await expect(page.getByRole("heading", { name: "CI inbound", exact: true })).toBeVisible();
  await expect(page.getByLabel("Incoming webhook URL"))
    .toContainText("/ingest/v1/" + createdSource.id + "/");
  await projectNavigation.getByRole("link", { name: "Issues", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Issues", exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Period" })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Search failures" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Sort by" })).toBeVisible();
  await projectNavigation.getByRole("link", { name: "Project settings", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Project settings" })).toBeVisible();
  const identity = page.getByLabel("Project details");
  await expect(identity.getByText(longProject, { exact: true })).toBeVisible();
  await expect(identity.locator("input")).toHaveCount(0);
  await expect(identity.getByRole("button", { name: "Copy Project ID" })).toBeVisible();
  await page.getByRole("button", { name: "Edit project name" }).click();
  await expect(page.getByRole("dialog", { name: "Edit project name" })).toBeVisible();
  await page.getByRole("dialog", { name: "Edit project name" }).getByRole("button", { name: "Cancel" }).click();
  // Frontend-only CI may use the older backend without project deletion.
  // Probe the real endpoint with a deliberately nonmatching confirmation in
  // this disposable project. No successful deletion is permitted here.
  const deletionProbe = await page.request.delete("/api/projects/" + projectId, {
    headers: { origin: new URL(page.url()).origin },
    data: { confirmation_name: "not-the-integration-project-" + randomUUID() },
  });
  expect([400, 405]).toContain(deletionProbe.status());
  const deleteProject = page.getByRole("button", { name: "Delete project", exact: true });
  if (deletionProbe.status() === 405) {
    await expect(deleteProject).toHaveCount(0);
  } else {
    await expect(deleteProject).toBeVisible();
    await deleteProject.click();
    const deletionDialog = page.getByRole("dialog", { name: "Delete project" });
    const confirmDelete = deletionDialog.getByRole("button", { name: "Delete project", exact: true });
    await expect(confirmDelete).toBeDisabled();
    await deletionDialog.getByRole("textbox").fill("wrong project");
    await expect(confirmDelete).toBeDisabled();
    await deletionDialog.getByRole("textbox").fill(longProject);
    await expect(confirmDelete).toBeEnabled();
    await deletionDialog.getByRole("button", { name: "Cancel" }).click();
    await expect(deletionDialog).toHaveCount(0);
  }
  await page.getByRole("navigation", { name: "Project settings" }).getByRole("link", { name: "API keys" }).click();
  await expect(page.getByRole("button", { name: /Generate API key/ })).toBeVisible();
  await expect(page.getByRole("table", { name: "API keys" })).toBeVisible();
  await page.getByRole("button", { name: /Generate API key/ }).click();
  const createKeyDialog = page.getByRole("dialog", { name: "Generate API key" });
  await expect(createKeyDialog.getByLabel("Key name")).toBeVisible();
  await createKeyDialog.getByRole("button", { name: "Cancel" }).click();

  await page.getByRole("link", { name: "Billing", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Billing", level: 1, exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Manage plans, allowances and payments for Integration Workspace.", { exact: true })).toBeVisible();
  const billingTabs = page.getByRole("navigation", { name: "Billing sections" });
  const plansTab = billingTabs.getByRole("button", { name: "Plans & credits", exact: true });
  await expect(billingTabs.getByRole("button", { name: "Overview", exact: true })).toHaveAttribute("aria-pressed", "true");
  await billingTabs.getByRole("button", { name: "Payment history", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Payment history" })).toBeVisible();
  await expect(page.getByText("Integration Workspace / " + longProject, { exact: true })).toBeVisible();
  await plansTab.click();
  await expect(plansTab).toHaveAttribute("aria-pressed", "true");
  const currency = page.getByRole("radiogroup", { name: "Display currency" });
  await expect(currency).toBeVisible();
  await currency.locator(".currency-option", { hasText: "USD" }).click();
  const comparison = page.getByRole("region", { name: "Compare plans", exact: true });
  await expect(comparison.getByRole("heading", { name: "Free", exact: true })).toBeVisible();
  await expect(comparison.getByRole("heading", { name: "Flex", exact: true })).toBeVisible();
  await expect(comparison.getByRole("heading", { name: "Team", exact: true })).toBeVisible();
  const offers = page.getByRole("region", { name: "Upgrade", exact: true });
  const settlementNotice = offers.getByText(
    "All payments are charged in GHS.",
    { exact: true },
  );
  await expect(offers.getByText("≈ USD 7.92", { exact: true })).toBeVisible();
  await expect(settlementNotice).toBeVisible();
  await expect(offers.getByText(/Estimated · charged/)).toHaveCount(0);
  await page.reload();
  await plansTab.click();
  await expect(currency.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(offers.getByRole("heading", { name: "Team", exact: true })).toBeVisible();
  await expect(offers.getByRole("heading", { name: "Flex", exact: true })).toBeVisible();
  const flexOffer = offers.getByRole("article").filter({
    has: page.getByRole("heading", { name: "Flex", exact: true }),
  });
  await expect(flexOffer.locator(".billing-offer-price")).toContainText(/\/ [\d,]+ event credits/);
  const quantity = flexOffer.getByRole("combobox", { name: "Credits to buy" });
  const oneBundle = Number((await flexOffer.locator(".billing-offer-price").textContent())!
    .match(/\/ ([\d,]+) event credits/)?.[1]?.replaceAll(",", ""));
  expect(oneBundle).toBeGreaterThan(0);
  if (!(await quantity.isVisible())) {
    await expect(flexOffer.getByText(/one bundle per payment/i)).toBeVisible();
    await expect(flexOffer.getByText(/Buying more Flex credits/i)).toHaveCount(0);
  }
  await expect(flexOffer.getByRole("button", { name: /Buy credits/ })).toHaveCount(1);
  await expect(offers.getByText("Configured resource allowances")).toHaveCount(0);
  await expect(offers.getByText(/Only limits reported/i)).toHaveCount(0);
  await expect(offers.getByText(/Active projects \(workspace\)/)).toHaveCount(0);
  await expect(offers.getByText(/By continuing, you agree/)).toBeVisible();
  const renewalOptIn = offers.getByRole("checkbox", { name: /Automatically renew every 30 days/ });
  if (await renewalOptIn.count()) {
    await expect(offers.getByText(/Optional\. .* per renewal with an eligible card/)).toBeVisible();
    await expect(renewalOptIn).not.toBeChecked();
    await renewalOptIn.check();
    await expect(renewalOptIn).toBeChecked();
    await renewalOptIn.uncheck();
  }
  let checkoutBody: unknown;
  await page.route(/\/billing\/(?:flex-)?checkout$/, async (route) => {
    checkoutBody = route.request().postDataJSON();
    await route.fulfill({
      status: 503,
      json: { detail: "Test checkout unavailable" },
    });
  });
  const checkout = page.getByRole("button", { name: "Upgrade to Team" });
  const verificationUnavailable = page.getByText(
    "Plan checkout is unavailable until the current price can be verified.",
    { exact: false },
  );
  // Frontend-only branches can run against an older real Django backend.
  // A missing capability must block checkout, not silently drop the quote.
  if (await verificationUnavailable.isVisible()) {
    await expect(checkout).toBeDisabled();
    expect(checkoutBody).toBeUndefined();
  } else {
    page.once("dialog", async (dialog) => {
      expect(dialog.message().replace(/\s/g, " ")).toContain(
        "The charge is GHS 99.00",
      );
      await dialog.accept();
    });
    await checkout.click();
    await expect.poll(() => checkoutBody).toEqual({
      plan_code: "team", auto_renew: false,
      expected_plan_amount_minor: 9900, expected_plan_currency: "GHS",
    });
    await expect(
      page.getByText("Test checkout unavailable", { exact: true }),
    ).toBeVisible();
  }
  if (await quantity.isVisible()) {
    const tenBundles = quantity.locator('option[value="10"]');
    const optionCredits = (10 * oneBundle).toLocaleString("en-GB") + " credits";
    await expect(tenBundles).toHaveText("≈ USD 24.00 · " + optionCredits);
    await quantity.selectOption("10");
    await currency.locator(".currency-option", { hasText: "EUR" }).click();
    await expect(tenBundles).toHaveText("≈ EUR 21.00 · " + optionCredits);
    await expect(quantity).toHaveValue("10");
    await expect(flexOffer.locator(".billing-offer-price")).toContainText("≈ EUR 21.00");
    await currency.locator(".currency-option", { hasText: "GHS" }).click();
    await expect(tenBundles).toHaveText("GHS 300.00 · " + optionCredits);
    await currency.locator(".currency-option", { hasText: "USD" }).click();
    await expect(tenBundles).toHaveText("≈ USD 24.00 · " + optionCredits);
    await expect(flexOffer.locator(".billing-offer-price")).toContainText(
      (10 * oneBundle).toLocaleString("en-GB") + " event credits",
    );
    checkoutBody = undefined;
    page.once("dialog", async (dialog) => {
      const message = dialog.message().replace(/\s/g, " ");
      expect(message).toContain("The charge is GHS 300.00");
      expect(message).toContain((10 * oneBundle).toLocaleString("en-GB") + " prepaid event credits");
      await dialog.dismiss();
    });
    const buyFlex = flexOffer.getByRole("button", { name: /Buy credits/ });
    await buyFlex.click();
    expect(checkoutBody).toBeUndefined();
    page.once("dialog", async (dialog) => { await dialog.accept(); });
    await buyFlex.click();
    await expect.poll(() => checkoutBody).toEqual({
      plan_code: "flex", auto_renew: false, expected_plan_currency: "GHS",
      expected_plan_amount_minor: 30000, flex_bundles: 10,
      expected_flex_credits: 10 * oneBundle,
    });
  }
  const originalBillingTheme = await page.evaluate(() => document.documentElement.dataset.theme);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of [320, 390, 768, 1366]) {
      await page.setViewportSize({ width, height: 768 });
      await expect(settlementNotice).toBeVisible();
      await expect(offers.getByText("≈ USD 7.92", { exact: true })).toBeVisible();
      await expect(checkout).toBeVisible();
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
        "Actual billing overflow in " + theme + " at " + width,
      ).toBeLessThanOrEqual(3);
      expect(await offers.locator(".billing-plan-row").evaluateAll((rows) =>
        rows.every((row) => row.scrollWidth <= row.clientWidth + 2)
      ), "Billing offer row overflows its container").toBe(true);
    }
  }
  await page.evaluate((value) => {
    if (value) document.documentElement.dataset.theme = value;
    else delete document.documentElement.dataset.theme;
  }, originalBillingTheme);
  await page.setViewportSize({ width: 1440, height: 1000 });


  await page.getByRole("link", { name: "Workspace settings", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Workspace settings", exact: true })).toBeVisible();
  const teamTab = page.getByRole("navigation", { name: "Workspace settings tabs" }).getByRole("link", { name: "Team", exact: true });
  await teamTab.click();
  await expect(teamTab).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("heading", { name: "Members", exact: true })).toBeVisible();
  await page.goto("/dashboard/projects/" + projectId + "/events");

  // Real support calls through Next.js and Django, not mocked browser routes.
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const supportPanel = page.getByRole("dialog", { name: "Hookstride Support" });
  const supportQuestion = page.getByRole("textbox", {
    name: "Your support question",
  });
  await supportQuestion.fill("what is my project id");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(supportPanel).toContainText("Project ID:", { timeout: 15_000 });
  await expect(supportPanel.locator(".hs-dashboard-support-answer").last()).toBeVisible();
  await expect(supportPanel).toContainText(projectId);
  await supportQuestion.fill("what is my source id");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(supportPanel).toContainText("Source ID:", { timeout: 15_000 });
  await expect(supportPanel).toContainText(createdSource.id!);

  // Exact allowance facts and confirmed Support actions use the real backend.
  await supportQuestion.fill("How many event units remain?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(supportPanel).toContainText("999 event units remaining", {
    timeout: 15_000,
  });
  await page
    .getByRole("button", { name: "Project assistance", exact: true })
    .click();
  const userActions = page.getByRole("region", {
    name: "More confirmed actions",
  });
  await expect(userActions).toBeVisible();
  await userActions
    .getByLabel("Action", { exact: true })
    .selectOption("event.test");
  await userActions
    .getByLabel("Destination", { exact: true })
    .selectOption(createdDestination.destination!.id!);
  await userActions.getByRole("button", { name: "Review this action" }).click();
  await expect(
    userActions.getByRole("button", { name: "Confirm this action" }),
  ).toBeVisible();
  for (const width of [320, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      ),
    ).toBeLessThanOrEqual(3);
  }
  await userActions
    .getByRole("button", { name: "Confirm this action" })
    .click();
  await expect(
    userActions.getByText(
      "Event accepted for delivery. Check Activity for the result.",
      { exact: true },
    ),
  ).toBeVisible();
  await expect(supportPanel).toContainText("998 of 1000 events remaining");
  await page
    .getByRole("button", { name: "Back to chat", exact: false })
    .click();
  await page.setViewportSize({ width: 1440, height: 1000 });

  // Inspect the accepted event without losing the delivery-list route.
  await page.goto("/dashboard/projects/" + projectId + "/events");
  const listUrl = page.url();
  const detail = page
    .getByRole("link", { name: /View delivery details for/ })
    .first();
  const firstDeliveryRow = page.getByRole("table", { name: "Delivery records" }).getByRole("row").nth(1);
  const eventCell = firstDeliveryRow.locator('[data-field="event"]');
  const statusText = firstDeliveryRow.locator(".activity-status");
  const originalLogTheme = await page.locator("html").getAttribute("data-theme");
  const originalEventName = await detail.textContent();
  const longEventName = "routing.typed.qa." + "unbroken".repeat(13);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of [320, 390, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(statusText).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
      if (width > 390) continue;
      // Keep the real Django/Next row and link; stress its layout with a worst-case unbroken name.
      await detail.evaluate((link, name) => { link.textContent = name; }, longEventName);
      await expect(detail).toHaveText(longEventName);
      await expect(eventCell).toHaveCSS("grid-column-start", "1");
      await expect(eventCell).toHaveCSS("grid-column-end", "-1");
      await expect(firstDeliveryRow.locator('[data-field="destination"]')).toBeVisible();
      expect(await firstDeliveryRow.evaluate((row) => {
        const href = row.querySelector("a")!;
        return href.scrollWidth <= href.clientWidth + 1 &&
          row.scrollWidth <= row.clientWidth + 1 &&
          document.documentElement.scrollWidth <= innerWidth + 3;
      })).toBe(true);
    }
  }
  await detail.evaluate((link, text) => { link.textContent = text; }, originalEventName);
  await page.evaluate((value) => { document.documentElement.dataset.theme = value ?? "light"; }, originalLogTheme);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await detail.click();
  const inspector = page.getByRole("dialog");
  await inspector
    .getByRole("button", { name: "Attempts", exact: true })
    .click();
  await expect(
    inspector.getByRole("heading", { name: "Delivery timeline" }),
  ).toBeVisible();
  await expect(inspector.getByText("No delivery attempts yet.")).toBeVisible();
  expect(page.url()).toBe(listUrl);
  await page.keyboard.press("Escape");
  await expect(inspector).not.toBeVisible();
  await expect(detail).toBeFocused();
  await page.goto(listUrl);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();

  // Server recovery works after the browser's conversation token is lost.
  await page.evaluate(
    (id) => sessionStorage.removeItem("hookstride:support:" + id),
    projectId,
  );
  await page.reload();
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const restored = page.getByRole("dialog", { name: "Hookstride Support" });
  await expect(restored).toContainText(createdSource.id!, { timeout: 15_000 });
  await page.getByRole("button", { name: "Conversation history" }).click();
  await expect(page.getByLabel("Conversation history")).toContainText(
    "what is my project id",
  );

  // Delete the persisted conversation, not just its browser token.
  await page.getByRole("button", { name: "Back to conversation" }).click();
  page.once("dialog", (dialog) => dialog.accept());
  const savedConversation = await page.evaluate(
    (id) => sessionStorage.getItem("hookstride:support:" + id),
    projectId,
  );
  expect(Boolean(savedConversation)).toBe(true);
  const deleted = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/support/ai") &&
      response.request().method() === "DELETE",
  );
  await page.getByRole("button", { name: "Delete this conversation" }).click();
  expect((await deleted).status()).toBe(200);
  const gone = await page.request.get(
    "/api/support/ai?conversation=" + encodeURIComponent(savedConversation!),
  );
  expect(gone.status()).toBe(403);
  await expect(restored).not.toContainText(createdSource.id!);
  await page.reload();
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).not.toContainText(createdSource.id!);

  // Even an authenticated, existing cookie must fail when its ciphertext
  // has been modified. The server must not accept the raw or tampered value.
  const midpoint = Math.floor(browserSession!.value.length / 2);
  const forgedValue =
    browserSession!.value.slice(0, midpoint) +
    (browserSession!.value[midpoint] === "A" ? "B" : "A") +
    browserSession!.value.slice(midpoint + 1);
  await page.context().addCookies([{ ...browserSession!, value: forgedValue }]);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login/);

  if (process.env.HOOKSTRIDE_E2E_ERASURE === "1") {
    await page.context().addCookies([browserSession!]);
    await page.goto("/dashboard/account");
    await expect(
      page.getByRole("heading", { name: "Delete account" }),
    ).toBeVisible();
    page.once("dialog", dialog => dialog.accept());
    await page.getByRole("button", { name: "Email a deletion link" }).click();
    await expect(page.getByRole("status")).toContainText("Check your email");
    const deletionLink = (
      JSON.parse(await readFile(path, "utf8")) as { deletion_link: string }
    ).deletion_link;
    const other = await browser.newContext({ ignoreHTTPSErrors: true });
    try {
      const copied = await other.newPage();
      await copied.goto(deletionLink);
      await expect(copied).toHaveURL(/\/account\/deletion\/confirm/);
      await expect(
        copied
          .getByRole("region", { name: "Confirm account deletion" })
          .getByRole("alert"),
      ).toContainText("original signed-in browser");
      await expect(copied.getByRole("button", { name: "Permanently delete my account" })).toHaveCount(0);
      await other.addCookies([browserSession!]);
      await copied.goto(deletionLink);
      await expect(copied.getByRole("region", { name: "Confirm account deletion" }).getByRole("alert")).toContainText("original signed-in browser");
    } finally {
      await other.close();
    }
    await page.goto(deletionLink);
    page.once("dialog", dialog => dialog.accept());
    await page
      .getByRole("button", { name: "Permanently delete my account" })
      .click();
    await expect(page).toHaveURL(/\/account\/deletion\/complete/);
    await expect(page.getByRole("status")).toContainText("Account deletion is queued");
    expect((await page.context().cookies()).some(c => c.name === "hookstride_web_session")).toBe(false);
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/login/);
  }
});

test("cross-origin browser mutations remain forbidden", async ({ request }) => {
  const result = await request.post("/api/auth/start", {
    headers: { Origin: "https://untrusted.example.test" },
    data: { email: "blocked@example.test" },
  });
  expect(result.status()).toBe(403);
  expect(await result.json()).toEqual({ detail: "Invalid origin." });
  const removal = await request.delete("/api/support/ai", {
    headers: { Origin: "https://untrusted.example.test" },
    data: { clear_history: true },
  });
  expect(removal.status()).toBe(403);
});
