import { expect, test } from "@playwright/test";

test("payload format anchors lead to the existing delivery settings APIs", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs#payload-transformation");
  const formats = page.locator("#payload-transformation");
  await expect(formats).toContainText("Original JSON");
  await expect(formats).toContainText("Field map");
  await expect(page.locator("#destination-payload-format")).toHaveCount(1);
  const preview = "endpoint-post-control-v2-projects-project-id-delivery-preview";
  await expect(formats.getByRole("link", { name: "Preview API example" })).toHaveAttribute("href", "#" + preview);
  await formats.getByRole("link", { name: "Preview API example" }).click();
  await expect(page.locator("details#" + preview)).toHaveJSProperty("open", true);

  const contract = "control-v2-projects-project-id-destinations-destination-id-delivery";
  await page.locator("#inbound-routing").getByRole("link", { name: "Delivery contract API" }).click();
  await expect(page.locator("details#endpoint-post-" + contract)).toHaveJSProperty("open", true);
  for (const method of ["get", "post"]) {
    const card = page.locator("details#endpoint-" + method + "-" + contract);
    await expect(card.locator("summary")).toBeVisible();
    await expect(card).toContainText("Control token");
  }
});
