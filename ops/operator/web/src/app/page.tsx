import type { Metadata } from "next";
import { HookstrideOpsDashboard } from "@/components/ops/ops-dashboard";

export const metadata: Metadata = {
  title: "Hookstride Operations Console",
  robots: { index: false, follow: false },
};

export default function OpsHomePage() {
  return (
    <HookstrideOpsDashboard environmentLabel="Production" liveMode={false} />
  );
}
