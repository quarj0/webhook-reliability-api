import type { Metadata } from "next";
import { DashboardSupport } from "@/components/dashboard-support";

export const metadata: Metadata = { title: "Support & Docs" };

export default function DashboardHelpPage() {
  return (
    <section className="space-y-5" aria-labelledby="dashboard-help-title">
      <header>
        <h1 id="dashboard-help-title">Support &amp; Docs</h1>
        <p>AI troubleshooting and support tickets</p>
      </header>
      <DashboardSupport />
    </section>
  );
}
