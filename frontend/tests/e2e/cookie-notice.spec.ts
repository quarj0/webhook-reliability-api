import { expect, test } from "@playwright/test";

test("first-visit cookie information is visible, non-consenting and dismissible", async ({
  page,
}) => {
  await page.goto("/");
  const notice = page.getByRole("complementary", {
    name: "Cookie information",
  });
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("essential cookies");
  await expect(notice).toContainText(
    "do not currently use advertising cookies",
  );
  await expect(
    notice.getByRole("link", { name: "How storage works" }),
  ).toHaveAttribute("href", "/cookies");
  await expect(notice.getByRole("button", { name: "Got it" })).toBeVisible();
  await expect(notice.getByRole("button", { name: /accept all/i })).toHaveCount(
    0,
  );

  await notice.getByRole("button", { name: "Got it" }).click();
  await expect(notice).toHaveCount(0);
  await page.reload();
  await expect(notice).toHaveCount(0);
  expect(
    await page.evaluate(() =>
      localStorage.getItem("hookstride-cookie-notice-v1"),
    ),
  ).toBe("acknowledged");
});

test("storage notice fits mobile viewports", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/cookies");
  const notice = page.getByRole("complementary", {
    name: "Cookie information",
  });
  await expect(notice).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(3);
  await expect(
    page.getByRole("heading", { name: "Cookie and Storage Policy" }),
  ).toBeVisible();
});

test("privacy notice discloses recipient categories without a hosting inventory", async ({
  page,
}) => {
  await page.goto("/subprocessors");
  await expect(
    page.getByRole("heading", { name: /Categories of service providers/ }),
  ).toBeVisible();
  const content = page.locator("main");
  await expect(content).toContainText("Hosting, storage and network security");
  await expect(content).toContainText("Transactional communications");
  await expect(content).toContainText("Payment processing");
  for (const vendor of ["Cloudflare", "Contabo", "Resend"]) {
    await expect(content.getByText(vendor, { exact: false })).toHaveCount(0);
  }
  await expect(
    page.getByRole("link", { name: /contact privacy support/i }),
  ).toHaveAttribute("href", "/support?topic=privacy#send-message");
});

test("cookie notice and support launcher remain separately clickable", async ({
  page,
}) => {
  await page.goto("/");
  const notice = page.getByRole("complementary", {
    name: "Cookie information",
  });
  const support = page.getByRole("button", { name: "Open Hookstride Support" });
  await expect(notice).toBeVisible();
  await expect(support).toBeVisible();
  for (const width of [320, 375, 768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const information = (await notice.boundingBox())!;
    const launcher = (await support.boundingBox())!;
    expect(information.y + information.height).toBeLessThanOrEqual(
      launcher.y - 4,
    );
  }
  await notice.getByRole("button", { name: "Got it" }).click();
  await expect(notice).toHaveCount(0);
  await support.click();
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toBeVisible();
});
