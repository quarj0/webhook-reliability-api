import { expect, test } from "@playwright/test";

test("docs show the published Go SDK and eight language examples", async ({ page }) => {
  await page.route("**/*", async (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      await route.continue();
    } else {
      await route.abort();
    }
  });
  await page.goto("/docs#language-sdks");
  const section = page.getByRole("region", { name: "Language SDKs" });
  await expect(section.locator("#sdk-install-go")).toHaveText("go get github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0");
  await expect(section.getByRole("link", { name: "SDK source and setup guides" })).toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks");
  await expect(section.getByRole("link", { name: "Go release notes" })).toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks/releases/tag/sdk%2Fgo%2Fv0.1.0");
  await expect(section.getByRole("link", { name: "HTTP quickstart" })).toHaveAttribute("href", "/docs#quickstart");
  const languages = ["Python", "Node.js", "Go", "PHP", "Java", "Rust", "C++", "Ruby"];
  await expect(section.locator("details")).toHaveCount(languages.length);
  for (const language of languages) {
    await expect(section.getByText(language, { exact: true })).toBeVisible();
  }
  await section.getByText("Go", { exact: true }).click();
  await expect(section.locator("#sdk-example-go")).toContainText("github.com/quarj0/hookstride-sdks/sdk/go");
  await section.getByText("Node.js", { exact: true }).click();
  await expect(section.locator("#sdk-example-node")).toBeVisible();
  await expect(section.locator("#sdk-example-node")).toContainText("client.sendEvent");
});
