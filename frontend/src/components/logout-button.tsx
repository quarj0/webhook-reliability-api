"use client";

import { LogOut } from "lucide-react";
import { useRouter } from "next/navigation";
import toast from "react-hot-toast";
import { useState } from "react";

export function LogoutButton({
  className = "text-sm muted hover:text-white",
  iconOnly = false,
  authenticated = true,
}: {
  className?: string;
  iconOnly?: boolean;
  authenticated?: boolean;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className={className}
      aria-label={iconOnly ? "Sign out" : undefined}
      title={iconOnly ? "Sign out" : undefined}
      aria-busy={busy}
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        if (!authenticated) {
          router.replace("/login");
          return;
        }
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
      {iconOnly ? <LogOut className="size-4" aria-hidden="true" /> : busy ? "Signing out..." : "Sign out"}
    </button>
  );
}
