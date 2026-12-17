import { test, expect } from "@playwright/test";
import { createHash, createHmac } from "node:crypto";
import { buildLoginMetadataAttestation } from "../../src/lib/login-metadata-contract";

const origin = "https://frontend.example.test";
const token = "whrctl_fixture_session";
const key = "metadata-fixture-only-32-characters";
const timestamp = 1_800_000_000;

function request(headers: Record<string, string>, url = origin + "/api/auth/verify") {
  return { url, headers: new Headers(headers) };
}

test("edge metadata signature binds the exact body and token digest", () => {
  const result = buildLoginMetadataAttestation(
    request({
      "cf-ray": "fixture",
      "cf-connecting-ip": "2001:db8::2",
      "x-forwarded-for": "198.51.100.8",
      "user-agent": "Mozilla Chrome/130",
    }), token, key, origin, timestamp,
  )!;
  expect(JSON.parse(result.body)).toEqual({
    timestamp, ip: "2001:db8::2", user_agent: "Mozilla Chrome/130",
  });
  const digest = createHash("sha256").update(token).digest("hex");
  expect(result.signature).toBe(createHmac("sha256", key)
    .update("hookstride-login-metadata:v1\n" + digest + "\n" + result.body).digest("hex"));
  expect(result.body).not.toContain(token);
  expect(result.body).not.toContain(key);
  const other = buildLoginMetadataAttestation(
    request({"cf-ray":"fixture","cf-connecting-ip":"2001:db8::2","user-agent":"Mozilla Chrome/130"}),
    token + "_other", key, origin, timestamp,
  );
  expect(other?.signature).not.toBe(result.signature);
});

test("missing edge evidence and Worker subrequests do not supply an IP", () => {
  const candidates: Record<string, string>[] = [
    { "x-forwarded-for": "203.0.113.2" },
    { "cf-connecting-ip": "203.0.113.2" },
    { "cf-ray": "fixture", "cf-connecting-ip": "203.0.113.2", "cf-worker": "other.example" },
    { "cf-ray": "fixture", "cf-connecting-ip": "2a06:98c0:3600::103" },
    { "cf-ray": "fixture", "cf-connecting-ip": "fe80::1%eth0" },
    { "cf-ray": "fixture", "cf-connecting-ip": "198.51.100.2,203.0.113.2" },
  ];
  for (const headers of candidates) {
    const result = buildLoginMetadataAttestation(request(headers), token, key, origin, timestamp);
    expect(JSON.parse(result!.body).ip).toBeNull();
  }
});

test("signing is unavailable without a proper secret and matching frontend origin", () => {
  expect(buildLoginMetadataAttestation(request({}), token, "", origin, timestamp)).toBeNull();
  expect(buildLoginMetadataAttestation(
    request({}, "https://untrusted.example.test"), token, key, origin, timestamp,
  )).toBeNull();
  const result = buildLoginMetadataAttestation(
    request({"user-agent":"a".repeat(513)}), token, key, origin, timestamp,
  );
  expect(JSON.parse(result!.body).user_agent).toBeNull();
});
