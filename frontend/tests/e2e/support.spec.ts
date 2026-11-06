import { expect, test } from "@playwright/test";

test("Hookstride Support streams grounded answers and feedback", async ({ page }) => {
  const token = "signed-test-conversation";
  await page.route("**/api/support/ai", async (route) => {
    const body = route.request().postDataJSON() as { message: string };
    expect(body.message).toContain("destination");
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"' + token +
        '","references":[{"title":"Incoming webhooks","url":"/docs#inbound-routing"}]}\n\n' +
        'event: delta\ndata: {"text":"Add an HTTPS destination to your project."}\n\n' +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000001"}\n\n',
    });
  });
  await page.route("**/api/support/feedback", async (route) => {
    const body = route.request().postDataJSON() as { helpful: boolean };
    expect(body.helpful).toBe(true);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ saved: true }),
    });
  });
  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(page.getByRole("dialog", { name: "Hookstride Support" })).toBeVisible();
  await page.getByRole("textbox", { name: "Your support question" }).fill("How do I add a destination?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Add an HTTPS destination to your project.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Incoming webhooks" })).toHaveAttribute("href", "/docs#inbound-routing");
  await page.getByRole("button", { name: "Helpful answer", exact: true }).click();
  await expect(page.getByRole("button", { name: "Helpful answer", exact: true })).toHaveAttribute("aria-pressed", "true");
});

test("visitors can create a human escalation without sharing a bearer token", async ({ page }) => {
  await page.route("**/api/support/tickets", async (route) => {
    const headers = route.request().headers();
    expect(headers.authorization).toBeUndefined();
    const input = route.request().postDataJSON() as { category: string; email: string };
    expect(input.category).toBe("billing");
    expect(input.email).toBe("visitor@example.com");
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({ reference: "HS-123456789ABC", status: "open" }),
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: /Need a person.*Create a support ticket/ }).click();
  await page.getByRole("combobox", { name: "Category" }).selectOption("billing");
  await page.getByRole("textbox", { name: "Subject" }).fill("Billing status mismatch");
  await page.getByRole("textbox", { name: /Reply email/ }).fill("visitor@example.com");
  await page.getByRole("textbox", { name: "Details" }).fill("The payment was completed but my status did not update.");
  await page.getByRole("button", { name: "Create ticket" }).click();
  await expect(page.getByText("HS-123456789ABC")).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(3);
});

test("support chat handles a failed model response without exposing credentials", async ({ page }) => {
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Support is temporarily unavailable." }),
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("textbox", { name: "Your support question" }).fill("Why did my webhook fail?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText("Support is temporarily unavailable.");
});
