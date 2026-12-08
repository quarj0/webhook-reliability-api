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
    page.getByRole("heading", { name: "Projects", exact: true }),
  ).toBeVisible();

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
  await expect(page.getByText(/Free workspaces can have one active project/)).toBeVisible();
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
    page.getByRole("heading", { name: "Projects", exact: true }),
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
  await expect(allowance.getByText(/Automatic retries do not consume additional units/)).toBeHidden();
  await accounting.focus();
  await page.keyboard.press("Enter");
  await expect(allowance.getByText(/Automatic retries do not consume additional units/)).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(allowance.getByText(/Automatic retries do not consume additional units/)).toBeHidden();
  await expect(allowance).toContainText("1,000");
  await expect(
    page.getByRole("heading", { name: "API keys", exact: true }),
  ).toBeVisible();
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
  ).toBeVisible();
  expect(
    await page
      .getByRole("heading", { name: "Delivery health" })
      .evaluate((heading) => {
        const setup = document.querySelector(".hs-project-keys");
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
            Array.from(document.querySelectorAll("main *"))
              .filter((n) => n.getBoundingClientRect().right > innerWidth + 3)
              .slice(-20)
              .map(
                (n) =>
                  n.tagName +
                  "." +
                  n.className +
                  ":" +
                  Math.round(n.getBoundingClientRect().width),
              )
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
  await expect(
    projectNavigation.getByRole("link", { name: "Failure alerts", exact: true }),
  ).toHaveAttribute("href", "/dashboard/projects/" + projectId + "/alerts");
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

  const alertsLink = projectNavigation.getByRole("link", { name: "Failure alerts", exact: true });
  await alertsLink.click();
  await expect(page.getByRole("heading", { name: "Delivery alerts", exact: true })).toBeVisible();
  await expect(alertsLink).toHaveAttribute("aria-current", "page");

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
  await reportingWindow.getByRole("link", { name: "30 days" }).click();
  await expect(
    reportingWindow.getByRole("link", { name: "30 days" }),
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
  await expect(page.getByText("0 results", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Retry delivery logs" }).click();
  await expect(
    page.getByText("No deliveries match the selected filters."),
  ).toBeVisible();
  await expect(page).toHaveURL(/q=history-outage-fixture/);
  await expect(
    page.getByRole("combobox", { name: "Events per page" }),
  ).toHaveValue("10");

  await page.goto(deliveryLogs);
  await page.waitForLoadState("networkidle");
  await expect(
    page.getByRole("heading", { name: "Delivery inspector", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("No deliveries yet. Send a test event to see it here."),
  ).toBeVisible();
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
    page.getByText("No attempts on this delivery page."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Deliveries", exact: true }).click();
  const activityRoute = "**/api/projects/" + projectId + "/events*";
  await page.route(activityRoute, (route) =>
    route.fulfill({ status: 503, body: "Unavailable" }),
  );
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  const staleActivity = page.getByText(
    "Live updates are unavailable. Showing the last available activity; updates retry automatically.",
  );
  await expect(staleActivity).toBeVisible();
  await expect(
    page.getByText("No deliveries yet. Send a test event to see it here."),
  ).toBeVisible();
  await page.setViewportSize({ width: 320, height: 900 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(3);
  await page.unroute(activityRoute);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(staleActivity).not.toBeVisible();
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
  await destinationSetup
    .getByRole("button", { name: "Enter the tunnel URL" })
    .click();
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
  await destinationSecret.getByRole("button", { name: "Done" }).click();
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
  await testDestination.getByRole("button", { name: "Done" }).click();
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

  await page.getByRole("link", { name: "Connections", exact: true }).click();
  const providerCards = page.getByRole("group", { name: "Provider" });
  await expect(
    providerCards.getByRole("radio", { name: /Custom/ }),
  ).toBeChecked();
  await expect(
    providerCards.getByRole("radio", { name: /Shopify/ }),
  ).toBeDisabled();
  await providerCards.getByRole("radio", { name: /GitHub/ }).check();
  await expect(page.getByLabel(/Provider verification secret/)).toBeVisible();
  await providerCards.getByRole("radio", { name: /Custom/ }).check();
  await page.getByRole("textbox", { name: "Source name" }).fill("CI inbound");
  await page
    .getByRole("combobox", { name: "Default destination" })
    .selectOption({ label: "CI Receiver" });
  const sourceCreated = page.waitForResponse(
    (response) =>
      response
        .url()
        .endsWith("/api/control/projects/" + projectId + "/incoming/sources") &&
      response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Create incoming source" }).click();
  const sourceResponse = await sourceCreated;
  expect(sourceResponse.status(), await sourceResponse.text()).toBe(201);
  const createdSource = (await sourceResponse.json()) as {
    id?: string;
    signing_secret?: string;
  };
  expect(createdSource.id).toMatch(/^[a-f0-9-]{36}$/i);
  expect(typeof createdSource.signing_secret).toBe("string");
  expect(createdSource.signing_secret?.length ?? 0).toBeGreaterThan(16);
  await expect(
    page.getByText("CI inbound", { exact: true }).first(),
  ).toBeVisible();
  await expect(
    page
      .getByRole("row")
      .filter({ hasText: "CI inbound" })
      .filter({ hasText: "CI Receiver" }),
  ).toContainText("*");
  const connectionSecret = page.getByRole("dialog", {
    name: "Save your connection signing secret",
  });
  await expect(connectionSecret).toBeVisible({ timeout: 15_000 });
  const sourceShown = await connectionSecret
    .locator(".hs-secret-dialog-value")
    .textContent();
  expect(sourceShown?.trim() === createdSource.signing_secret).toBe(true);
  await connectionSecret.getByRole("button", { name: "Done" }).click();

  await page.getByRole("link", { name: "Billing", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Billing for " + longProject }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Payment history" }),
  ).toBeVisible();
  const currency = page.getByRole("radiogroup", { name: "Display currency" });
  await expect(currency).toBeVisible();
  await currency.locator(".currency-option", { hasText: "USD" }).click();
  await expect(page.getByText("≈ USD 7.92", { exact: true })).toBeVisible();
  await expect(
    page.getByText("Estimated · charged GHS 99.00", { exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(currency.getByRole("radio", { name: /^USD/ })).toBeChecked();
  const renewalOptIn = page.getByRole("checkbox", { name: /Automatically renew every 30 days/ });
  if (await renewalOptIn.count()) await expect(renewalOptIn).not.toBeChecked();
  let checkoutBody: unknown;
  await page.route("**/billing/checkout", async (route) => {
    checkoutBody = route.request().postDataJSON();
    await route.fulfill({
      status: 503,
      json: { detail: "Test checkout unavailable" },
    });
  });
  page.once("dialog", async (dialog) => {
    expect(dialog.message().replace(/\s/g, " ")).toContain(
      "The charge is GHS 99.00",
    );
    await dialog.accept();
  });
  await page.getByRole("button", { name: "Upgrade to Team" }).click();
  await expect.poll(() => checkoutBody).toEqual({ plan_code: "team" });
  await expect(
    page.getByText("Test checkout unavailable", { exact: true }),
  ).toBeVisible();
  for (const width of [320, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      ),
      "Actual billing overflow at " + width,
    ).toBeLessThanOrEqual(3);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });

  // Show exact checkout terms only after a live-mode contract response; a
  // separate user action is required before sending the immutable quote ID.
  const rates_attribution_url = "https://www.exchangerate-api.com";
  const flexOffer = {
    plan_code: "flex", flex_bundles: 1, list_amount_minor: 299,
    list_currency: "USD", credits_per_purchase: 10000, monthly_event_quota: null,
  };
  const teamOffer = {
    plan_code: "team", flex_bundles: 1, list_amount_minor: 1699,
    list_currency: "USD", credits_per_purchase: 0, monthly_event_quota: 100000,
  };
  const quoteId = randomUUID();
  let confirmationBody: unknown;
  await page.route("**/billing/usd-quote", async route => {
    if (route.request().method() === "GET") {
      await route.fulfill({ json: {
        offers: [flexOffer, teamOffer], settlement_currency: "GHS",
        rates_attribution_url, auto_renew: false, test_mode: false,
      } });
    } else {
      expect(route.request().postDataJSON()).toEqual({ plan_code: "flex", flex_bundles: 1 });
      await route.fulfill({ status: 201, json: {
        ...flexOffer, quote_id: quoteId, amount_minor: 3738, currency: "GHS",
        expires_at: new Date(Date.now() + 60000).toISOString(),
        rates_attribution_url, test_mode: false,
      } });
    }
  });
  await page.route("**/billing/usd-checkout", async route => {
    confirmationBody = route.request().postDataJSON();
    await route.fulfill({ status: 409, json: { detail: "Expired" } });
  });
  await page.reload();
  const usd = page.getByLabel("USD checkout", { exact: true });
  await expect(usd.getByRole("button", { name: "Get Flex quote" })).toBeVisible();
  await expect(usd.getByText(/Paystack test mode|no real charge|does not enable automatic renewal/i)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Upgrade to Team" })).toHaveCount(0);
  await usd.getByRole("button", { name: "Get Flex quote" }).click();
  const quote = usd.getByRole("region", { name: "Review checkout quote" });
  await expect(quote.getByText(/GHS\s*37\.38/)).toBeVisible();
  await expect(quote.getByText(/test mode|automatic renewal/i)).toHaveCount(0);
  await expect(quote.getByRole("link", { name: "Rates By Exchange Rate API" })).toBeVisible();
  expect(confirmationBody).toBeUndefined();
  await quote.getByRole("button", { name: "Confirm and continue to Paystack" }).click();
  await expect.poll(() => confirmationBody).toEqual({ quote_id: quoteId });
  await expect(usd.getByRole("status")).toContainText("changed or expired");
  await expect(quote).toHaveCount(0);
  await page.unroute("**/billing/usd-quote");
  await page.unroute("**/billing/usd-checkout");

  await page.getByRole("link", { name: "Team", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Team & permissions" }),
  ).toBeVisible();

  // Real support calls through Next.js and Django, not mocked browser routes.
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const supportPanel = page.getByRole("dialog", { name: "Hookstride Support" });
  const supportQuestion = page.getByRole("textbox", {
    name: "Your support question",
  });
  await supportQuestion.fill("what is my project id");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(supportPanel).toContainText("Project ID:", { timeout: 15_000 });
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
  await expect(supportPanel).toContainText("998 of 1000 event units remaining");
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
  await page.goto("/dashboard/projects/" + projectId + "/team");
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
    await page.getByRole("button", { name: "Email a deletion link" }).click();
    await expect(page.getByRole("status")).toContainText("Check your email");
    const deletionLink = (
      JSON.parse(await readFile(path, "utf8")) as { deletion_link: string }
    ).deletion_link;
    const other = await browser.newContext({ ignoreHTTPSErrors: true });
    try {
      await other.addCookies([browserSession!]);
      const copied = await other.newPage();
      await copied.goto(deletionLink);
      await copied
        .getByRole("button", { name: "Permanently delete my account" })
        .click();
      await expect(
        copied
          .getByRole("region", { name: "Confirm account deletion" })
          .getByRole("alert"),
      ).toContainText("original signed-in browser");
    } finally {
      await other.close();
    }
    await page.goto(deletionLink);
    await page
      .getByRole("button", { name: "Permanently delete my account" })
      .click();
    await expect(page.getByRole("status")).toContainText(
      "Account deletion is queued",
    );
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
