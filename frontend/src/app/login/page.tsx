import type { Metadata } from "next";
import LoginClient from "./login-client";
import { googleSignInEnabled } from "@/lib/google-signin-policy";

export const metadata: Metadata = {
  title: "Sign in · Hookstride",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default function LoginPage() {
  return (
    <LoginClient
      googleEnabled={googleSignInEnabled(
        process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN,
      )}
    />
  );
}