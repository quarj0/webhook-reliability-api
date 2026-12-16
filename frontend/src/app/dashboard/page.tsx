import type { Metadata } from 'next';
import { redirect } from 'next/navigation';
import Dashboard from '@/components/new-dashboard/dashboard';
import { sessionToken } from '@/lib/session';
import '@/components/new-dashboard/dashboard.css';

export const metadata: Metadata = {
  title: 'Dashboard',
  robots: { index: false, follow: false },
};

export default async function DashboardPage() {
  // Signed-in users must never mistake the local preview for real project data.
  if (await sessionToken()) redirect('/dashboard/live');
  return <Dashboard initialEnvironment="Testing" />;
}
