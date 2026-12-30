import { expect, test } from "@playwright/test";

const widget = "https://incidents.betterstack.com/widgets/announcement.js";

test("public announcement is isolated and displays plain text with the official status link", async ({
  page,
}) => {
  await page.route(widget, (route) =>
    route.fulfill({
      contentType: "application/javascript",
      body: `
      const banner = document.createElement("div");
      banner.className = "betteruptime-announcement";
      const message = document.createElement("span");
      message.className = "betteruptime-announcement__message";
      message.textContent = "Scheduled maintenance at 22:00 UTC.";
      banner.append(message);
      document.body.append(banner);
    `,
    }),
  );

  await page.goto("/integrations");
  const provider = page.locator('iframe[title="Status announcement provider"]');
  await expect(provider).toHaveAttribute("sandbox", "allow-scripts");
  const banner = page.locator(".status-announcement");
  await expect(banner).toContainText("Scheduled maintenance at 22:00 UTC.");
  await expect(
    banner.getByRole("link", { name: "View status" }),
  ).toHaveAttribute("href", "https://status.hookstride.com/");

  await page
    .frameLocator('iframe[title="Status announcement provider"]')
    .locator(".betteruptime-announcement")
    .evaluate((element) => {
      (element as HTMLElement).hidden = true;
    });
  await expect(banner).toHaveCount(0);
});

test("no announcement leaves the public page usable", async ({ page }) => {
  await page.route(widget, (route) =>
    route.fulfill({
      contentType: "application/javascript",
      body: "// No published announcement.",
    }),
  );
  await page.goto("/integrations");
  await expect(
    page.getByRole("heading", { name: "Connect the tools you already use.", level: 1 }),
  ).toBeVisible();
  await expect(page.locator(".status-announcement")).toHaveCount(0);
});
