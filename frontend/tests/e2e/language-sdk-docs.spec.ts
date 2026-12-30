import { expect, test } from "@playwright/test";

test("docs show the published Go SDK and eight language examples", async ({ page }) => {
  // Exercise all eight install and copy flows on the slower self-hosted browser.
  test.setTimeout(90_000);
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
  const clipboard = page.locator("html");
  await section.getByRole("button", { name: "Copy SDK source checkout commands" }).click();
  await expect(clipboard).toHaveAttribute("data-sdk-clipboard", /git clone https:\/\/github\.com\/quarj0\/hookstride-sdks\.git/);
  await expect(section.getByRole("link", { name: "HTTP quickstart" })).toHaveAttribute("href", "/docs#quickstart");
  const languages = [
    ["python", "Python", "python -m pip install ./sdk/python"],
    ["node", "Node.js", "npm install /absolute/path/to/hookstride-sdks/sdk/node"],
    ["go", "Go", "go mod edit -replace github.com/quarj0/hookstride-sdks/sdk/go=/absolute/path/to/hookstride-sdks/sdk/go"],
    ["php", "PHP", "composer install"],
    ["java", "Java", "mvn -f sdk/java/pom.xml install"],
    ["rust", "Rust", 'hookstride = { path = "/absolute/path/to/hookstride-sdks/sdk/rust" }'],
    ["cpp", "C++", "cmake --install build/hookstride-cpp"],
    ["ruby", "Ruby", "gem install --local ./hookstride-0.2.0.gem"],
  ] as const;
  await expect(section.locator("details")).toHaveCount(languages.length);
  for (const [id, name, command] of languages) {
    const guide = section.locator("#sdk-" + id);
    const summary = guide.locator("summary").getByText(name, { exact: true });
    await expect(summary).toBeVisible();
    await summary.click();
    const install = guide.locator(id === "go" ? "#sdk-install-go" : "#sdk-install-" + id + "-0");
    const example = guide.locator("#sdk-example-" + id);
    await expect(install).toBeVisible();
    await expect(install).toContainText(command);
    await expect(example).toBeVisible();
    await guide.getByRole("button", { name: "Copy " + name + " example", exact: true }).click();
    await expect(clipboard).toHaveAttribute("data-sdk-clipboard", (await example.textContent())!.trim());
    if (id === "go") {
      await guide.getByRole("button", { name: "Copy Go install current source command", exact: true }).click();
      await expect(clipboard).toHaveAttribute("data-sdk-clipboard", (await install.textContent())!.trim());
      await expect(guide.getByRole("link", { name: "Go release notes" })).toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks/releases/tag/sdk%2Fgo%2Fv0.1.0");
      await expect(example).toContainText("github.com/quarj0/hookstride-sdks/sdk/go");
    }
    await expect(guide.getByRole("link", { name: name + " source on GitHub" }))
      .toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks/tree/22793b656bd1564818fd3a5336a5fda0e5c1d385/sdk/" + id);
    await summary.click();
  }
});
