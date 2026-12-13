import { expect, test } from "@playwright/test";

const languages = [
  ["python", "Python", "python -m pip install ./sdk/python"],
  ["node", "Node.js", "npm install /absolute/path/to/hookstride-sdks/sdk/node"],
  ["go", "Go", "go get github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0"],
  ["php", "PHP", "composer install"],
  ["java", "Java", "mvn -f sdk/java/pom.xml install"],
  ["rust", "Rust", 'hookstride = { path = "/absolute/path/to/hookstride-sdks/sdk/rust" }'],
  ["cpp", "C++", "cmake --install build/hookstride-cpp"],
  ["ruby", "Ruby", "gem install --local ./hookstride-0.1.0.pre.1.gem"],
] as const;

test.beforeEach(async ({ page, baseURL }) => {
  if (!baseURL) throw new Error("Missing Playwright baseURL");
  const origin = new URL(baseURL).origin;
  await page.route((url) => url.origin !== origin, (route) => route.abort());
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
});

test("docs list eight SDKs and link to the HTTP quickstart", async ({ page }) => {
  const section = page.getByRole("region", { name: "Language SDKs" });
  const clipboard = page.locator("html");
  await section.getByRole("button", { name: "Copy SDK source checkout commands" }).click();
  await expect(clipboard).toHaveAttribute("data-sdk-clipboard", /git clone https:\/\/github\.com\/quarj0\/hookstride-sdks\.git/);
  await expect(section.getByRole("link", { name: "HTTP quickstart" })).toHaveAttribute("href", "/docs#quickstart");
  await expect(section.locator("details")).toHaveCount(languages.length);
});

for (const group of [languages.slice(0, 3), languages.slice(3, 6), languages.slice(6)]) {
  test(`SDK guides install, show examples and copy them: ${group.map(([, name]) => name).join(", ")}`, async ({ page }) => {
    const section = page.getByRole("region", { name: "Language SDKs" });
    const clipboard = page.locator("html");
    for (const [id, name, command] of group) {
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
        await guide.getByRole("button", { name: "Copy Go install command", exact: true }).click();
        await expect(clipboard).toHaveAttribute("data-sdk-clipboard", command);
        await expect(guide.getByRole("link", { name: "Go release notes" })).toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks/releases/tag/sdk%2Fgo%2Fv0.1.0");
        await expect(example).toContainText("github.com/quarj0/hookstride-sdks/sdk/go");
      }
      await expect(guide.getByRole("link", { name: name + " source on GitHub" }))
        .toHaveAttribute("href", "https://github.com/quarj0/hookstride-sdks/tree/main/sdk/" + id);
      await summary.click();
      await expect(example).toBeHidden();
    }
  });
}
