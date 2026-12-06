import { expect, test } from "@playwright/test";

test("dev docs show eight source SDKs, not published registry packages", async ({ page }) => {
  await page.route("**/*", async (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      await route.continue();
    } else {
      await route.abort();
    }
  });
  await page.goto("/docs#language-sdks");
  const section = page.getByRole("region", { name: "Language SDKs" });
  await expect(section.getByText("These SDKs are not published to package registries.", { exact: false })).toBeVisible();
  await expect(section.getByRole("link", { name: "HTTP quickstart" })).toHaveAttribute("href", "/docs#quickstart");
  await expect(section.getByText("Browser JavaScript should call your own backend", { exact: false })).toBeVisible();
  const languages = ["Python", "Node.js", "Go", "PHP", "Java", "Rust", "C++", "Ruby"];
  await expect(section.locator("details")).toHaveCount(languages.length);
  for (const language of languages) {
    await expect(section.locator("summary").getByText(language, { exact: true })).toBeVisible();
  }
  await section.locator("summary").getByText("Node.js", { exact: true }).click();
  await expect(section.locator("#sdk-example-node")).toBeVisible();
  await expect(section.locator("#sdk-example-node")).toContainText("client.sendEvent");
});
