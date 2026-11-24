import { expect, test } from "@playwright/test";
import { signInDestination, supportTicketDestination } from "../../src/lib/support-ticket";

test("ticket sign-in returns only to a valid local ticket reference", () => {
  const path = "/support/tickets/HS-123456789ABC";
  expect(supportTicketDestination(path.toLowerCase())).toBe(path);
  expect(signInDestination(path)).toBe(path);

  for (const invalid of [
    "https://elsewhere.example/support/tickets/HS-123456789ABC",
    "//elsewhere.example/HS-123456789ABC",
    path + "?next=//elsewhere.example",
    "/support/tickets/../HS-123456789ABC",
    "/support/tickets/%2F%2Felsewhere.example",
    "/support/tickets/HS-123",
  ]) {
    expect(supportTicketDestination(invalid)).toBeNull();
    expect(signInDestination(invalid)).toBe("/dashboard");
  }
  const invitation = "/app/invitations/accept/?token=" + "A".repeat(32);
  expect(signInDestination(invitation)).toBe(invitation);
});
