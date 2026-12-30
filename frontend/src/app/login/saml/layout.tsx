import type { ReactNode } from "react";

export const metadata = { title: "Enterprise SSO", robots: { index: false, follow: false } };

export default function SAMLLayout({ children }: { children: ReactNode }) {
  return children;
}
