import { expect, test } from "@playwright/test";
test("local JSON validator preserves exact input",async({page})=>{
 await page.goto("/tools/webhook-payload-validator");
 await page.getByLabel("JSON payload").fill('{"id":9007199254740993}');
 await page.getByRole("button",{name:"Validate JSON"}).click();
 await expect(page.locator(".acq-code pre")).toContainText('9007199254740993');
 await page.getByLabel("JSON payload").fill('{');
 await page.getByRole("button",{name:"Validate JSON"}).click();
 await expect(page.locator(".acq-tool [role=alert]")).toBeVisible();
});
test("retry calculator uses capped delays",async({page})=>{
 await page.goto("/tools/webhook-retry-calculator");
 await page.getByLabel("Initial delay (seconds)").fill("5");
 await page.getByLabel("Maximum delay (seconds)").fill("10");
 await page.getByLabel("Number of retries").fill("3");
 await page.getByRole("button",{name:"Calculate delays"}).click();
 await expect(page.locator(".acq-code pre")).toContainText("Retry 3: wait 10s · elapsed 25s");
});
