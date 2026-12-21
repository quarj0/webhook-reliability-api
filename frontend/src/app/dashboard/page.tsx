import type { Metadata } from 'next';
import { requireDashboardSession } from '@/lib/dashboard-session';
import Dashboard from '@/components/new-dashboard/dashboard';
import '@/components/new-dashboard/dashboard.css';

export const metadata: Metadata = {
  title: 'Dashboard',
  robots: { index: false, follow: false },
};

export const dynamic = 'force-dynamic';

export default async function DashboardPage() {
  await requireDashboardSession();
  return <Dashboard initialEnvironment={'Production'} authenticated />;
}
