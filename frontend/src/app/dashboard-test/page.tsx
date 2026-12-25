import type { Metadata } from 'next';
import { requireDashboardSession } from '@/lib/dashboard-session';
import Dashboard from '@/components/dashboard-preintegration/dashboard';
import '@/components/dashboard-preintegration/dashboard.css';
import '@/components/dashboard-preintegration/public-style-compat.css';

export const metadata: Metadata = {
  title: 'Dashboard — Testing',
  robots: { index: false, follow: false },
};

export const dynamic = 'force-dynamic';

export default async function DashboardPage() {
  // The original disconnected dashboard is restored, but private URLs still require sign-in.
  await requireDashboardSession();
  return <Dashboard initialEnvironment="Testing" />;
}
