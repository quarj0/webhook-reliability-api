import LoginClient from "./login-client";
import { googleSignInEnabled } from "@/lib/google-signin-policy";

export const metadata = {
  title: "Sign in",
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
