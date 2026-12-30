import type { Metadata } from 'next';
import { requireDashboardSession } from '@/lib/dashboard-session';
import { AdvancedAnalyticsPage } from '@/components/dashboard-analytics/advanced-analytics-page';
import '@/components/dashboard-preintegration/dashboard.css';
import '@/components/dashboard-preintegration/public-style-compat.css';

export const metadata: Metadata = {
  title: 'Delivery Analytics',
  robots: { index: false, follow: false },
};
export const dynamic = 'force-dynamic';

export default async function AnalyticsPage() {
  await requireDashboardSession();
  return <AdvancedAnalyticsPage />;
}
