import { expect, test } from "@playwright/test";

test("public integrations describe transformations without overstating availability", async ({ page }) => {
  await page.goto("/integrations#payload-formats", { waitUntil: "domcontentloaded" });
  const formats = page.getByRole("region", { name: "Routing and delivery formats" });
  await expect(formats.getByRole("heading", { name: "Payload formats and transformations" })).toBeVisible();
  await expect(formats).toContainText("standard envelope, original JSON, or a field map");
  await expect(formats).toContainText("not the original request bytes");
  await expect(formats).toContainText("destination’s own signing secret");
  await expect(formats).toContainText("rather than scripts");
  await expect(formats.getByText(/transformations.*are not supported/)).toHaveCount(0);
  await expect(page.locator("meta[name=description]")).toHaveAttribute("content", /original JSON or field mapping where available/);
  await expect(formats.getByText(/typed JSON conditions|automatic replay/i)).toHaveCount(0);
  await formats.getByRole("link", { name: "See the supported formats and setup." }).click();
  await expect(page).toHaveURL(/\/docs#destination-payload-format$/);
  const guide = page.locator("#destination-payload-format");
  await expect(guide.getByRole("heading", { name: "Choose a destination payload format" })).toBeVisible();
  await expect(guide).toContainText("not a copy of the upstream request bytes");
  await expect(guide).toContainText("Mapping does not run scripts");
  await expect(guide).toContainText("that destination’s signing secret");
});

test("home, how it works, API reference, and Support lead to the supported payload formats", async ({ page }) => {
  for (const [route, label, href] of [
    ["/", "See the destination payload format", "/integrations#payload-formats"],
    ["/how-it-works", "See how payload formats work", "/docs#destination-payload-format"],
    ["/docs/reference", "Compare the standard envelope, original JSON and field mapping.", "/docs#destination-payload-format"],
    ["/support", "payload formats", "/docs#destination-payload-format"],
  ]) {
    await page.goto(route, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("link", { name: label })).toHaveAttribute("href", href);
  }
});
