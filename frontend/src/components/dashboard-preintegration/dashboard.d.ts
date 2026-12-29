import type { ReactElement } from 'react';
export type DashboardEnvironment = 'Production' | 'Testing';
export default function Dashboard(props: { initialProfile: import("@/lib/account-profile").AccountProfile; initialEnvironment?: DashboardEnvironment; previewStudio?: boolean }): ReactElement;
