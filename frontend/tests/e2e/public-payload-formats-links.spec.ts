import { expect, test } from "@playwright/test";

test("payload format anchors lead to the existing delivery settings APIs", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs#payload-transformation");
  const formats = page.locator("#destination-payload-format #payload-transformation");
  await expect(formats).toContainText("Original JSON");
  await expect(formats).toContainText("Field map");
  const links = [
    ["read delivery settings", "endpoint-get-control-v2-projects-project-id-destinations-destination-id-delivery"],
    ["update the payload format", "endpoint-post-control-v2-projects-project-id-destinations-destination-id-delivery"],
  ] as const;
  for (const [name, target] of links) {
    await expect(formats.getByRole("link", { name })).toHaveAttribute("href", "/docs/reference#" + target);
  }
  await formats.getByRole("link", { name: "update the payload format" }).click();
  await expect(page.locator("details#" + links[0][1])).toBeVisible();
  await expect(page.locator("details#" + links[1][1])).toBeVisible();
});
