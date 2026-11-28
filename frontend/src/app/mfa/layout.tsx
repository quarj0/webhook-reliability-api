import type { ReactNode } from "react";

export const metadata = {
  title: "Verify your sign-in",
  robots: { index: false, follow: false },
};

export default function MfaLayout({ children }: { children: ReactNode }) {
  return children;
}
