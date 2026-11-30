"use client";

import { useRouter } from "next/navigation";
import toast from "react-hot-toast";
import { useState } from "react";

export function LogoutButton() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  return (
    <button
      className="text-sm muted hover:text-white"
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          const response = await fetch("/api/auth/logout", { method: "POST" });
          if (!response.ok) {
            toast.error("Sign-out could not be completed. Please retry.");
            setBusy(false);
            return;
          }
          const result = (await response.json()) as {
            revocation_unconfirmed?: boolean;
          };
          if (result.revocation_unconfirmed) {
            toast.error(
              "Signed out locally; server session revocation could not be confirmed.",
            );
          }
          router.replace("/login");
          router.refresh();
        } catch {
          toast.error("Sign-out could not be completed. Please retry.");
          setBusy(false);
        }
      }}
    >
      {busy ? "Signing out..." : "Sign out"}
    </button>
  );
}
