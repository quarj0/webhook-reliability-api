import { createCipheriv, createHash, createHmac, randomBytes, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

test.use({ trace: "off", screenshot: "off", video: "off" });

test("production-compatible typed routing and payload preview use real Next.js and Django", async ({ page, request, baseURL }) => {
  test.setTimeout(60_000);
  const fixture = JSON.parse(await readFile(process.env.HOOKSTRIDE_E2E_CODE_FILE + ".routing-proof", "utf8")) as {
    project: string; source: string; destination: string; token: string; expires: string; signing_secret: string;
  };
  const { project, source, destination, signing_secret } = fixture;
  const origin = new URL(baseURL!).origin;
  const iv = randomBytes(12);
  const key = createHash("sha256").update("test-only-cookie-encryption-secret-longer-than-32-characters").digest();
  const cipher = createCipheriv("aes-256-gcm", key, iv);
  const ciphertext = Buffer.concat([cipher.update(JSON.stringify({
    version: 1, token: fixture.token, expiresAt: Date.parse(fixture.expires),
  })), cipher.final()]);
  await page.context().addCookies([{
    name: "hookstride_web_session", value: Buffer.concat([iv, cipher.getAuthTag(), ciphertext]).toString("base64url"),
    url: origin, secure: true, httpOnly: true, sameSite: "Lax",
  }]);
  const authenticated = await page.request.get("/api/support/projects");
  expect(authenticated.status(), "disposable owner cookie must authenticate").toBe(200);
  const root = "/dashboard/projects/" + project;
  const incoming = "/api/control/projects/" + project + "/incoming";
  await page.goto(root + "/incoming");
  await expect(page.getByRole("heading", { name: "Incoming webhooks" })).toBeVisible();
  const routing = page.locator("#incoming-routing");
  await expect(routing).toBeVisible();
  const snapshot = await routing.evaluate((section) => ({
    expectedPage: location.pathname.endsWith("/incoming"),
    heading: section.querySelector("h3")?.textContent?.trim(),
    controls: Array.from(section.querySelectorAll("select")).map(select => ({
      caption: select.closest("label")?.querySelector("span")?.textContent?.trim(),
      optionCount: select.options.length,
      enabled: !select.disabled,
      includesFixture: Array.from(select.options).some(option =>
        ["Typed CI source (rules)", "CI payload receiver"].includes(option.textContent?.trim() ?? "")),
    })),
  }));
  const context = "Routing UI: " + JSON.stringify(snapshot);
  const sourceControl = routing.getByRole("combobox").filter({
    has: page.getByRole("option", { name: "Typed CI source (rules)", exact: true }),
  });
  const destinationControl = routing.getByRole("combobox").filter({
    has: page.getByRole("option", { name: "CI payload receiver", exact: true }),
  });
  await expect(sourceControl, context).toBeEnabled();
  await expect(destinationControl, context).toBeEnabled();
  await sourceControl.selectOption(source);
  await destinationControl.selectOption(destination);
  // The real browser controls must pick the seeded IDs before creating a rule.
  expect(await sourceControl.inputValue() === source).toBe(true);
  expect(await destinationControl.inputValue() === destination).toBe(true);
  await routing.getByLabel("Event pattern").fill("order.*");
  await routing.getByLabel("Use advanced conditions").check();
  const conditions = { mode: "all", rules: [{ path: "data.paid", op: "eq", value: true }] };
  await routing.getByLabel("Conditions (JSON)").fill(JSON.stringify(conditions));
  const createdPromise = page.waitForResponse(r => r.url().endsWith(incoming + "/condition-routes") && r.request().method() === "POST");
  await routing.getByRole("button", { name: "Add event route" }).click();
  const created = await createdPromise;
  expect(created.status()).toBe(201);
  expect((await created.json()).conditions).toEqual(conditions);
  await page.reload();
  const route = page.getByRole("row").filter({ hasText: "Typed CI source" }).filter({ hasText: "order.*" });
  await route.getByText("Advanced conditions", { exact: true }).click();
  await expect(route.locator("pre")).toContainText('"path": "data.paid"');
  const legacy = await page.request.post(incoming + "/routes", {
    headers: { Origin: origin }, data: { source, endpoint: destination, event_pattern: "order.*", conditions },
  });
  expect(legacy.status()).toBe(400);

  for (const [paid, type, routed] of [[true, "order.paid", 1], [1, "order.paid", 0], [true, "inventory.write", 0]] as const) {
    const body = JSON.stringify({ type, id: randomUUID(), data: { paid } });
    const time = Math.floor(Date.now() / 1000).toString();
    const signature = createHmac("sha256", signing_secret).update(time + "." + body).digest("hex");
    const response = await request.post("http://127.0.0.1:8765/ingest/v1/" + source + "/", {
      data: body, headers: { "Content-Type": "application/json", "X-Webhook-Timestamp": time,
        "X-Webhook-Signature": "sha256=" + signature },
    });
    expect(response.ok()).toBeTruthy();
    expect((await response.json()).routed).toBe(routed);
  }

  const delivery = root + "/destinations/" + destination + "/delivery";
  await page.goto(delivery);
  await page.getByLabel("Payload format").selectOption("mapped");
  await page.getByLabel("Field map (JSON)").fill('{"state":"payload.status"}');
  await page.getByLabel("Destination authorization").selectOption("bearer");
  await page.getByLabel("Receiver credential").fill("synthetic-ci-receiver-credential");
  let saves = 0;
  page.on("request", r => {
    if (r.url().endsWith("/destinations/" + destination + "/delivery") && r.method() === "POST") saves++;
  });
  const previewPromise = page.waitForResponse(r => r.url().endsWith("/delivery-preview") && r.request().method() === "POST");
  await page.getByLabel("Sample event type").press("Enter");
  const preview = await previewPromise;
  expect(preview.status()).toBe(200);
  expect(preview.request().postDataJSON()).not.toHaveProperty("credential");
  expect(JSON.parse((await preview.json()).body)).toEqual({ state: "paid" });
  await expect(page.locator("pre").filter({ hasText: /"state"\s*:\s*"paid"/ })).toBeVisible();
  expect(saves).toBe(0);
  await page.reload();
  await expect(page.getByLabel("Payload format")).toHaveValue("envelope");
  await page.getByLabel("Payload format").selectOption("mapped");
  await page.getByLabel("Field map (JSON)").fill('{"state":"payload.status"}');
  const savePromise = page.waitForResponse(r =>
    r.url().endsWith("/destinations/" + destination + "/delivery") && r.request().method() === "POST");
  await page.getByRole("button", { name: /Save delivery settings/ }).click();
  expect((await savePromise).ok()).toBeTruthy();
  expect(saves).toBe(1);
  await page.reload();
  await expect(page.getByLabel("Payload format")).toHaveValue("mapped");
  await expect(page.getByLabel("Field map (JSON)")).toHaveValue(/"state": "payload.status"/);
});
