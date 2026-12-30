import { expect, test } from "@playwright/test";

test("public delivery flow gives all three stages the same card treatment", async ({ page }) => {
  for (const theme of ["light", "dark"] as const) {
    await page.goto("/");
    if (await page.locator("html").getAttribute("data-theme") !== theme) {
      const toggle = page.getByRole("button", { name: `Switch to ${theme} mode` });
      await toggle.click();
    }

    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);

    const flow = page.getByRole("img", { name: /example delivery flow/i });
    const stages = flow.locator(".preview-event");
    await expect(stages).toHaveCount(3);
    await expect(stages.locator("small")).toHaveText(["EVENT", "QUEUE", "DESTINATION"]);
    await expect(stages.nth(2).getByText("Delivered", { exact: true })).toBeVisible();

    const style = await stages.evaluateAll((nodes) =>
      nodes.map((node) => {
        const value = getComputedStyle(node);
        return {
          radius: value.borderTopLeftRadius,
          border: value.borderTopWidth,
          borderColor: value.borderTopColor,
          padding: value.paddingInlineStart,
          background: value.backgroundColor,
          overflows: node.scrollWidth > node.clientWidth + 1,
        };
      }),
    );

    expect(style[2]).toMatchObject({ radius: "8px", border: "1px", padding: "12px", overflows: false });
    expect(style[0]).toEqual(style[2]);
    expect(style[1]).toEqual(style[2]);
  }
});
