import type { ReactElement } from 'react';
export type DashboardEnvironment = 'Production' | 'Testing';
export default function Dashboard(props?: { initialEnvironment?: DashboardEnvironment; authenticated?: boolean }): ReactElement;
