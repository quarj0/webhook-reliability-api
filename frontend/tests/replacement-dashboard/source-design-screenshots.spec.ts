import { expect, test } from "@playwright/test";

for (const [path, frame, ready] of [
  ["/docs", "docs", "#interactive-workbench"],
  ["/login?signup=1", "signup", ".hs-auth-panel"],
]) {
  test(`capture reviewed public ${frame} at the reported desktop viewport`, async ({ page }) => {
    await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
    await page.setViewportSize({ width: 1361, height: 647 });
    await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
    await page.goto(path);
    await expect(page.locator(ready)).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const capture = await page.screenshot({ path: `test-results/public-source-design/${frame}-1361x647.png`, animations: "disabled" });
    const pixel = await page.evaluate(async ({ png, frame }) => {
      const bytes = Uint8Array.from(atob(png), character => character.charCodeAt(0));
      const image = await createImageBitmap(new Blob([bytes], {type: "image/png"}));
      const canvas = document.createElement("canvas");
      canvas.width = image.width;
      canvas.height = image.height;
      const context = canvas.getContext("2d");
      if (!context) throw new Error("Screenshot pixels are unavailable");
      context.drawImage(image, 0, 0);
      const at = (x: number, y: number) => Array.from(context.getImageData(x, y, 1, 1).data).slice(0, 3);
      if (frame === "docs") return { canvas: at(1320, 145) };
      const field = document.querySelector("#auth-email");
      if (!field) throw new Error("Signup email field is unavailable");
      const box = field.getBoundingClientRect();
      return { canvas: at(1320, 590), field: at(Math.floor(box.right - 18), Math.floor(box.top + 8)) };
    }, { png: capture.toString("base64"), frame });
    expect(pixel.canvas.every(channel => channel <= 17), `${frame} must retain the source near-black canvas: ${pixel.canvas}`).toBe(true);
    if (pixel.field) expect(pixel.field.every(channel => channel >= 245), `Source signup needs a white email field: ${pixel.field}`).toBe(true);
  });
}
