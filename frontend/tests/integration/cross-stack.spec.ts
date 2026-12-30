import { createHmac, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";

import { expect, test } from "@playwright/test";

function codeFor(secret: string): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const bytes: number[] = [];
  let buffer = 0;
  let bits = 0;
  for (const character of secret.replace(/=+$/, "").toUpperCase()) {
    buffer = (buffer << 5) | alphabet.indexOf(character);
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((buffer >>> bits) & 0xff);
    }
  }
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
  const hash = createHmac("sha1", Buffer.from(bytes)).update(counter).digest();
  const offset = hash[hash.length - 1] & 0x0f;
  const value = (hash.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return value.toString().padStart(6, "0");
}

test("alert links require login and open the authorized production project", async ({ page }) => {
  test.setTimeout(90000);
  const path = "/dashboard/projects/" + randomUUID() + "/alerts";
  await page.goto(path);
  expect(new URL(page.url()).searchParams.get("next")).toBe(path);

  const email = "integration.owner." + randomUUID() + "@example.test";
  const headers = { Origin: "https://127.0.0.1:3213" };
  const post = async (route: string, data: Record<string,string>) => {
    const response = await page.request.post("/api/auth/" + route, { headers, data });
    expect(response.ok(), route + " HTTP " + response.status()).toBeTruthy();
    return response.json();
  };
  const { challenge } = await post("start", { email, workspace_name: "Integration Workspace" });
  const capture = JSON.parse(await readFile(process.env.HOOKSTRIDE_E2E_CODE_FILE!, "utf8"));
  expect(capture.email).toBe(email);
  const verification = await post("verify", { challenge, code: capture.code });
  if (verification.requires_mfa) {
    const { secret } = await post("mfa/enroll", {});
    await post("mfa/complete", { code: codeFor(secret) });
  }
  const session = (await page.context().cookies()).find(c => c.name === "hookstride_web_session");
  expect(session?.httpOnly).toBe(true);
  expect(session?.secure).toBe(true);
  const inventory = await page.request.get("/api/dashboard/live");
  expect(inventory.status()).toBe(200);
  const { projects } = await inventory.json();
  expect(projects).toHaveLength(1);
  await page.goto("/dashboard/projects/" + projects[0].id + "/alerts");
  await expect(page).toHaveURL(/\/dashboard\?.*section=alerts/);
  await expect(page.getByText("This project is unavailable.")).toHaveCount(0);
  await page.goto(path);
  await expect(page.getByRole("alert").filter({hasText:"This project is unavailable"})).toBeVisible();
});
