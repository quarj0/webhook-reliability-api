import {
  Cable, RefreshCw, ShieldCheck, Rss, Activity, AlertTriangle, Bell, Building2, CreditCard, FolderKanban,
  GitBranch, Key, Layers, LifeBuoy, Radio, Search, Terminal, UserCog, Webhook,
} from 'lucide-react';

export const pageTitles = {
  "overview": "Delivery Overview & Telemetry",
  "logs": "Delivery Inspector",
  "dlq": "Dead Letter Queue & Auto-Replay Recovery",
  "test-studio": "Interactive Test Webhook Studio",
  "sources": "Inbound Webhook Sources",
  "destinations": "Outbound Destinations & Auto-Replay Policies",
  "routing": "Conditional Routing & Payload Transforms",
  "portal": "Customer-Facing Webhook Portal",
  "alerts": "Failure Alerts & Notification Channels",
  "support": "AI Troubleshooting & Support",
  "projects": "Project Management & Provisioning",
  "workspace": "Workspace Settings & Collaborators",
  "security": "Scoped API Keys, MFA & Platform Security",
  "billing": "Billing, Prepaid Credits & Plan Quota",
  "account": "Personal Account, Email & Deletion",
};

export function buildDashboardNavigation({
  live = false,
  events,
  dlqEvents,
  dlqCount,
  sources,
  issues,
  projects,
  activeEnvironment,
}: {
  live?: boolean;
  events: unknown[];
  dlqEvents: unknown[];
  dlqCount?: number | null;
  sources: unknown[];
  issues: { muted?: boolean }[];
  projects: unknown[];
  activeEnvironment: string;
}) {
  return [

    {
      label: "Observability & Delivery",
      items: [
        { id: "overview", label: "Overview", icon: Activity },
        {
          id: "logs",
          label: "Delivery Inspector",
          icon: Search,
          badge: `${events.length}`,
        },
        {
          id: "dlq",
          label: "DLQ & Auto-Replay",
          icon: AlertTriangle,
          badge: dlqCount === undefined ? (dlqEvents.length > 0 ? String(dlqEvents.length) : null)
            : typeof dlqCount === "number" && dlqCount > 0 ? String(dlqCount) : null,
        },
        ...(live ? [{ id: "replays", label: "Replays", icon: RefreshCw }] : []),
        { id: "test-studio", label: "Test Webhook Studio", icon: Terminal },
      ],
    },
    {
      label: "Routing & Endpoints",
      items: [
        {
          id: "sources",
          label: "Inbound Sources",
          icon: Radio,
          badge: `${sources.length}`,
        },
        { id: "destinations", label: "Destinations", icon: Webhook },
        ...(live ? [
          { id: "polling", label: "Polling Streams", icon: Rss },
          { id: "mtls", label: "mTLS", icon: ShieldCheck },
          { id: "connections", label: "Connections", icon: Cable },
        ] : []),
        { id: "routing", label: "Routing & Transforms", icon: GitBranch },
        {
          id: "portal",
          label: "Customer Portal",
          icon: Layers,
          badge: null,
        },
      ],
    },
    {
      label: "Operations & Support",
      items: [
        {
          id: "alerts",
          label: "Alerts & Issues",
          icon: Bell,
          badge: `${issues.filter((i) => !i.muted).length}`,
        },
        { id: "support", label: "Support & Docs", icon: LifeBuoy },
      ],
    },
    {
      label: "Administration",
      items: [
        {
          id: "projects",
          label: "Projects",
          icon: FolderKanban,
          badge: `${projects.length}`,
        },
        { id: "workspace", label: "Workspace & Team", icon: Building2 },
        { id: "security", label: "API Keys & Security", icon: Key },
        { id: "billing", label: "Billing & Quota", icon: CreditCard },
        { id: "account", label: "Account Settings", icon: UserCog },
      ],
    },
    ];
}
