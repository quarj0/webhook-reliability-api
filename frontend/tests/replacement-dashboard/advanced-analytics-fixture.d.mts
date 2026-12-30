import type { AnalyticsSnapshot, AnalyticsWindow } from '../../src/lib/advanced-analytics';
export const analyticsProject: string;
export const analyticsOtherProject: string;
export const analyticsWorkspace: string;
export const analyticsDestination: string;
export const analyticsSource: string;
export function analyticsSnapshot(project?: string, window?: AnalyticsWindow, empty?: boolean, retention?: number): AnalyticsSnapshot;
