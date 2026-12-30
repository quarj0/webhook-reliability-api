import { notFound, redirect } from "next/navigation";
import { requireDashboardSession } from "@/lib/dashboard-session";
import { billingReturnDestination, checkoutReference } from "@/lib/dashboard-billing-return";

export const dynamic = "force-dynamic";
export const metadata = { robots: { index: false, follow: false }, referrer: "no-referrer" };

type Props = {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

export default async function BillingProviderReturn({ params, searchParams }: Props) {
  const [{ projectId }, data] = await Promise.all([params, searchParams]);
  const supplied = [data.reference, data.trxref].filter(value => value !== undefined);
  if (supplied.some(value => Array.isArray(value) || !checkoutReference(value)) ||
      new Set(supplied).size > 1) notFound();
  const target = billingReturnDestination(projectId, supplied[0] as string | undefined);
  if (!target) notFound();
  await requireDashboardSession(target);
  redirect(target);
}
