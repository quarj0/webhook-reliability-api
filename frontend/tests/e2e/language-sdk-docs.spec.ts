import { expect, test } from "@playwright/test";

test("docs show the published Go SDK and eight language examples", async ({ page }) => {
  await page.route("**/*", async (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      await route.continue();
    } else {
      await route.abort();
    }
  });
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async (value: string) => {
          document.documentElement.dataset.sdkClipboard = value;
        },
      },
    });
  });
  await page.goto("/docs#language-sdks");
  const section = page.getByRole("region", { name: "Language SDKs" });
  await expect(section.locator("#sdk-install-go")).toHaveText("go get github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0");
  await expect(section.getByRole("link", { name: "SDK source and setup guides" })).toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks");
  await expect(section.getByRole("link", { name: "Go release notes" })).toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks/releases/tag/sdk%2Fgo%2Fv0.1.0");
  await expect(section.getByRole("link", { name: "HTTP quickstart" })).toHaveAttribute("href", "/docs#quickstart");
  const clipboard = page.locator("html");
  await section.getByRole("button", { name: "Copy Go install command" }).click();
  await expect(clipboard).toHaveAttribute("data-sdk-clipboard", "go get github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0");
  const languages = [
    ["python", "Python"], ["node", "Node.js"], ["go", "Go"], ["php", "PHP"],
    ["java", "Java"], ["rust", "Rust"], ["cpp", "C++"], ["ruby", "Ruby"],
  ] as const;
  await expect(section.locator("details")).toHaveCount(languages.length);
  for (const [id, name] of languages) {
    const summary = section.locator("summary").getByText(name, { exact: true });
    await expect(summary).toBeVisible();
    await summary.click();
    await expect(section.getByRole("link", { name: name + " setup guide", exact: true }))
      .toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks/tree/main/sdk/" + id);
    const example = section.locator("#sdk-example-" + id);
    await expect(example).toBeVisible();
    await section.getByRole("button", { name: "Copy " + name + " example", exact: true }).click();
    await expect(clipboard).toHaveAttribute("data-sdk-clipboard", (await example.textContent())!.trim());
    await summary.click();
  }
  await expect(section.locator("#sdk-example-go")).toContainText("github.com/quarj0/hookstride-sdks/sdk/go");
  await expect(section.locator("#sdk-example-node")).toContainText("client.sendEvent");
});
