import type { Metadata } from 'next';
import Dashboard from '@/components/new-dashboard/dashboard';
import '@/components/new-dashboard/dashboard.css';

export const metadata: Metadata = {
  title: 'Dashboard — Testing',
  robots: { index: false, follow: false },
};

export default function DashboardPage() {
  return <Dashboard initialEnvironment="Testing" />;
}
