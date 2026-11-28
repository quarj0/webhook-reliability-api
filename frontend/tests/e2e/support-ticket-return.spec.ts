import { expect, test } from "@playwright/test";
import {
  signInDestination,
  supportTicketDestination,
  ticketsMatchingReference,
} from "../../src/lib/support-ticket";

test(
  "ticket sign-in returns only to a valid local ticket reference",
  { tag: "@device-independent" },
  () => {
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
  },
);

test(
  "reference links ignore unrelated tickets from an older API during rollout",
  { tag: "@device-independent" },
  () => {
    const other = { reference: "HS-111111111111", id: "other" };
    const expected = { reference: "HS-123456789ABC", id: "expected" };
    expect(ticketsMatchingReference([other], expected.reference)).toEqual([]);
    expect(
      ticketsMatchingReference([other, expected], expected.reference),
    ).toEqual([expected]);
    expect(ticketsMatchingReference([other], null)).toEqual([other]);
  },
);
