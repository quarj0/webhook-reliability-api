import assert from "node:assert/strict";
import { expect } from "@playwright/test";

/**
 * Run only with the local dashboard-reference fixture, never against Live.
 * Uses a separate simulated session so the reference fixture's projects are unchanged.
 */
export async function verifySandboxActions({ browser, origin, cookieValue }) {
  if (!["127.0.0.1", "localhost"].includes(new URL(origin).hostname)) throw new Error("Sandbox acceptance requires loopback");
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  try {
    await context.addCookies([{ name: "hookstride_web_session", value: cookieValue, url: origin, httpOnly: true }]);
    const page = await context.newPage();
    page.setDefaultTimeout(10_000);
    const requests = [];
    const errors = [];
    page.on("request", request => {
      const { pathname, origin: target } = new URL(request.url());
      if (pathname.startsWith("/api/") || !["GET","HEAD"].includes(request.method()) ||
          (target !== origin && !["https://fonts.googleapis.com","https://fonts.gstatic.com"].includes(target))) {
        requests.push([request.method(), request.url()]);
      }
    });
    page.on("pageerror", error => errors.push(error.message));
    const button = (name) => page.getByRole("button", { name, exact: typeof name === "string" });
    const nav = page.getByRole("navigation", { name: "Workspace navigation" });
    const go = (name) => nav.getByRole("button", { name, exact: typeof name === "string" }).click();
    const tab = (section, name) => page.getByRole("navigation", { name: section })
      .getByRole("button", { name, exact: true });
    const selectedProject = page.getByRole("combobox", { name: "Choose project" }).locator("option:checked");
    const selectProject = (label) => page.getByRole("combobox", { name: "Choose project" }).selectOption({ label });
    await page.goto(origin + "/dashboard-test");
    await expect(nav).toBeVisible();

    await go(/^Alerts & Issues/);
    await button("Mute Alerts").first().click();
    await tab("Alert sections", "Muted issues").click();
    await expect(button("Unmute Issue")).toBeVisible();
    await button("Unmute Issue").click();
    await expect(page.getByText("No muted issues in this project.")).toBeVisible();
    await tab("Alert sections", "Settings").click();
    await button("Simulate test notification").first().click();
    const alertActivity = page.getByRole("list", { name: "Simulated notification activity" });
    await expect(alertActivity).toContainText("Email Failure & Recovery Alerts · Simulated");

    await go("Projects");
    await button("New Project").click();
    await page.getByPlaceholder("e.g. Checkout Core EU").fill("Action suite scratch project");
    await button("Provision Project").click();
    await expect(selectedProject).toHaveText("Action suite scratch project");
    await go("Project settings");
    await page.getByRole("textbox", { name: "Project name" }).fill("Action suite edited project");
    await button("Save changes").click();
    await expect(selectedProject).toHaveText("Action suite edited project");

    await go("Destinations");
    await button("Register Destination").click();
    const createDest = page.getByRole("dialog", { name: "Register Outbound Destination" });
    await createDest.getByLabel("Destination Name").fill("Action suite receiver");
    await createDest.getByLabel("HTTPS Receiver URL").fill("https://receiver.example.test/initial");
    const registrationReplay = createDest.getByRole("switch", { name: "Automatic Outage Replay (Optional)" });
    if (await registrationReplay.getAttribute("aria-checked") === "false") await registrationReplay.click();
    await registrationReplay.click();
    await expect(registrationReplay).toHaveAttribute("aria-checked", "false");
    await registrationReplay.click();
    await createDest.getByRole("combobox", { name: "Auto-Replay cap" }).selectOption("10");
    await createDest.getByRole("button", { name: "Create Destination", exact: true }).click();
    await button("Manage destination Action suite receiver").click();
    const dest = page.getByRole("region", { name: "Test destination details" });
    await dest.getByLabel("Destination name", { exact: true }).fill("Action suite edited receiver");
    await dest.getByLabel("Destination URL", { exact: true }).fill("https://receiver.example.test/edited");
    await dest.getByRole("button", { name: "Save changes", exact: true }).click();
    await expect(dest.getByRole("heading", { name: "Action suite edited receiver" })).toBeVisible();
    await tab("Destination sections", "Delivery").click();
    await dest.getByLabel("Payload format").selectOption("raw");
    await dest.getByRole("button", { name: "Save delivery settings", exact: true }).click();
    await tab("Destination sections", "Health").click();
    await expect(dest.getByText("No simulated deliveries yet.")).toBeVisible();

    await go(/^Inbound Sources/);
    await button("New Source").click();
    await page.getByPlaceholder("e.g. Stripe EU Subscriptions").fill("Action suite source");
    await button("Provision Source URL").click();
    await button("View source details for Action suite source").click();
    const sourceName = page.getByLabel("Source name", { exact: true });
    await sourceName.fill("Action suite edited source");
    await button("Save changes").click();
    await expect(page.getByRole("heading", { name: "Action suite edited source", exact: true })).toBeVisible();

    await go("Routing & Transforms");
    await page.getByRole("combobox", { name: "Source", exact: true }).selectOption({ label: "Action suite edited source" });
    await page.getByRole("combobox", { name: "Destination", exact: true }).selectOption({ label: "Action suite edited receiver" });
    await page.getByLabel("Event filter", { exact: true }).fill("audit.*");
    await button("Save Test Connection").click();
    await expect(page.getByText("Action suite edited source → Action suite edited receiver")).toBeVisible();
    await button("Pause connection").click();
    await expect(button("Resume connection")).toBeVisible();
    await button("Resume connection").click();
    const preview = page.getByRole("region", { name: "Payload transform preview" });
    await preview.getByLabel("Raw input JSON").fill("{");
    await expect(preview.getByRole("status")).toContainText("Invalid JSON");
    await preview.getByLabel("Raw input JSON").fill('{"data":{"amount_paid":1234,"currency":"ghs"}}');
    await preview.getByLabel("Mapped topic").fill("audit.preview");
    await expect(preview.locator("pre")).toContainText('"topic": "audit.preview"');
    await expect(preview.locator("pre")).toContainText('"currency": "GHS"');
    await preview.getByLabel("Contract mode").selectOption("passthrough");
    await expect(preview.locator("pre")).not.toContainText("audit.preview");

    await go("Test Webhook Studio");
    await page.getByLabel("Simulated Receiver Response").selectOption("503");
    await button("Review signed test").click();
    const review = page.getByRole("region", { name: "Review simulated signed test" });
    await expect(review).toContainText("Action suite edited receiver");
    await review.getByRole("button", { name: "Send signed test", exact: true }).click();
    await expect(page.getByText(/No request was sent/).first()).toBeVisible();
    await page.keyboard.press("Escape");
    await go("Destinations");
    await button("Manage destination Action suite edited receiver").click();
    await tab("Destination sections", "Delivery").click();
    await expect(dest.getByLabel("Payload format")).toHaveValue("raw");
    await expect(dest.getByRole("combobox", { name: /Auto-Replay cap/ })).toHaveValue("10");
    await dest.getByRole("button", { name: "Simulate recovery", exact: true }).click();
    await go(/^Delivery Inspector/);
    await expect(page.getByRole("row").filter({ hasText: "Action suite edited receiver" })).toContainText("Delivered");

    await go("API Keys & Security");
    await button("Generate Key").click();
    const keyDialog = page.getByRole("dialog", { name: "Generate API key" });
    await keyDialog.getByLabel("Key name").fill("Action suite key");
    await keyDialog.getByLabel("Key lifetime").selectOption("7");
    const generateKey = keyDialog.getByRole("button", { name: "Generate API key" });
    await expect(generateKey).toBeDisabled();
    await keyDialog.getByRole("checkbox", { name: /Read events/ }).check();
    await generateKey.click();
    await expect(keyDialog).toHaveCount(0);
    const createdKey = page.getByRole("row").filter({ hasText: "Action suite key" });
    await expect(createdKey).toContainText("events:read");
    await expect(createdKey).not.toContainText("events:write");
    const expiration = new Date();
    expiration.setUTCDate(expiration.getUTCDate() + 7);
    await expect(createdKey).toContainText(expiration.toISOString().slice(0, 10));

    await go("Account Settings");
    await tab("Account settings tabs", "Security").click();
    const mfa = page.getByRole("switch", { name: "Simulated authenticator app" });
    const wasEnabled = await mfa.getAttribute("aria-checked");
    await mfa.click();
    await expect(mfa).toHaveAttribute("aria-checked", wasEnabled === "true" ? "false" : "true");
    await tab("Account settings tabs", "Control tokens").click();
    await page.getByRole("textbox", { name: "Token name" }).fill("Action suite token");
    await button("Create token").click();
    await expect(button("Revoke Action suite token")).toBeVisible();

    await go("Support & Docs");
    await page.getByRole("textbox", { name: "Diagnostic question" }).fill("Action suite ticket");
    await button("Inspect mock deliveries").click();
    await expect(page.getByText(/simulated events:.*delivered/)).toBeVisible();
    await button("Create Test Support Ticket").click();
    await page.getByLabel("Subject").fill("Cancelled ticket draft");
    await button("Cancel").click();
    await expect(page.getByText("No simulated tickets yet.")).toBeVisible();
    await button("Create Test Support Ticket").click();
    await page.getByLabel("Subject").fill("Action suite ticket");
    await page.getByLabel("What happened?").fill("A fixture delivery needs further investigation.");
    await button("Create simulated ticket").click();
    await expect(page.getByText("Simulated ticket created. Reference:", { exact: false })).toBeVisible();
    await expect(page.getByRole("list", { name: "Simulated support tickets" })).toContainText("Action suite ticket");

    await go("Billing & Quota");
    await tab("Billing sections", "Plans & credits").click();
    await button(/^Buy .*Flex Credits/).click();
    await tab("Billing sections", "Payment history").click();
    const payments = page.getByRole("region", { name: "Simulated payment history" });
    await expect(payments).toContainText(/Simulated Flex credit purchase/i);

    await page.reload();
    await expect(selectedProject).toHaveText("Action suite edited project");
    await go("Routing & Transforms");
    await expect(page.getByText("Action suite edited source → Action suite edited receiver")).toBeVisible();
    await button("Delete connection").click();
    await expect(page.getByText("No connections yet.")).toBeVisible();
    await go("Destinations");
    await button("Manage destination Action suite edited receiver").click();
    await dest.getByRole("button", { name: "Delete test destination", exact: true }).click();
    await dest.getByLabel("Type Action suite edited receiver to confirm").fill("Action suite edited receiver");
    await dest.getByRole("button", { name: "Confirm delete test destination", exact: true }).click();
    await expect(button("Manage destination Action suite edited receiver")).toHaveCount(0);
    await go("Account Settings");
    await tab("Account settings tabs", "Control tokens").click();
    await button("Revoke Action suite token").click();
    await expect(button("Revoke Action suite token")).toHaveCount(0);
    await go("Billing & Quota");
    await tab("Billing sections", "Payment history").click();
    await expect(payments).toContainText(/Simulated Flex credit purchase/i);
    await selectProject("Checkout Core");
    await go(/^Alerts & Issues/);
    await tab("Alert sections", "Activity").click();
    await expect(alertActivity).toContainText("Email Failure & Recovery Alerts · Simulated");

    assert.deepEqual(errors, [], "Test actions produce no browser exceptions");
    assert.deepEqual(requests, [], "Test actions make no application API calls, writes, or third-party delivery requests");
  } finally {
    await context.close();
  }
}
