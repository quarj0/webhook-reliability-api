import type { ClipboardEvent } from "react";

/** A complete pasted code is one verification attempt; partial text stays editable. */
export function pastedVerification(
  event: ClipboardEvent<HTMLInputElement>,
  kind: "email" | "totp" | "mfa",
  verify: (code: string) => void,
) {
  let code = event.clipboardData.getData("text").trim().replace(/\s/g, "");
  const valid =
    kind === "email"
      ? /^(?:[0-9]{8}|[A-HJ-NP-Z2-9]{8})$/i.test(code)
      : /^\d{6}$/.test(code) ||
        (kind === "mfa" && /^[a-f0-9]{16}$/i.test(code));
  if (!valid) return;
  event.preventDefault();
  code = kind === "email" ? code.toUpperCase() : code.toLowerCase();
  verify(code);
}
