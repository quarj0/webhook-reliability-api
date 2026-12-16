import type { Metadata } from 'next';
import { sessionToken } from '@/lib/session';
import Dashboard from '@/components/new-dashboard/dashboard';
import '@/components/new-dashboard/dashboard.css';

export const metadata: Metadata = {
  title: 'Dashboard — Testing',
  robots: { index: false, follow: false },
};

export default async function DashboardPage() {
  const authenticated = Boolean(await sessionToken());
  return <Dashboard initialEnvironment={'Testing'} authenticated={authenticated} />;
}
