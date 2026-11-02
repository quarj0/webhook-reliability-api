"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { LogoutButton } from "@/components/logout-button";

type Props = { email?: string; workspaceName?: string };

export function DashboardSidebar({ email, workspaceName }: Props) {
  const pathname = usePathname();
  const [expanded, setExpanded] = useState(false);
  const match = pathname.match(/^\/dashboard\/projects\/([a-f\d-]{36})(?:\/|$)/i);
  const projectBase = match ? "/dashboard/projects/" + match[1] : "";
  const navigation = [
    { label: "Overview", icon: "⌂", href: projectBase || "/dashboard" },
    { label: "Destinations", icon: "↗", href: projectBase ? projectBase + "/destinations" : "/dashboard" },
    { label: "API keys", icon: "⌘", href: projectBase ? projectBase + "/#keys" : "/dashboard" },
    { label: "Integration", icon: "{ }", href: projectBase ? projectBase + "/incoming" : "/docs" },
    { label: "Activity", icon: "◷", href: projectBase ? projectBase + "/events" : "/dashboard" },
    { label: "Documentation", icon: "▤", href: "/docs" },
    { label: "Authenticator", icon: "◇", href: "/mfa" },
    { label: "Team", icon: "♙", href: projectBase ? projectBase + "/team" : "/dashboard" },
    { label: "Billing", icon: "▦", href: projectBase ? projectBase + "/billing" : "/dashboard" },
  ];
  return <aside className="console-sidebar">
    <Link className="console-brand" href="/dashboard" aria-label="Hookstride dashboard">
      <span className="auth-mark">W<span>.</span></span>
      <strong>HOOKSTRIDE <small>WORKSPACE</small></strong>
    </Link>
    <button className="console-mobile-menu" data-hs-workspace-menu="" type="button" aria-controls="workspace-navigation"
      aria-expanded={expanded} onClick={()=>setExpanded(v=>!v)}>
      <span aria-hidden="true">☰</span> <span className="mobile-menu-text">Menu</span>
    </button>
    <span className="side-label">WORKSPACE</span>
    <div className="sidebar-workspace"><span className="workspace-avatar">{(workspaceName || "H").slice(0,1).toUpperCase()}</span>
      <span>{workspaceName || "Hookstride"}<small>Developer console</small></span>
    </div>
    <nav className={"console-nav" + (expanded ? " is-open" : "")} aria-label="Workspace navigation" id="workspace-navigation">
      {navigation.map(({label,icon,href})=><Link key={label} href={href}
        className={pathname===href || (href!=="/dashboard" && pathname.startsWith(href + "/")) ? "current" : ""}
        onClick={()=>setExpanded(false)}>
        <span className="nav-symbol" aria-hidden="true">{icon}</span><span>{label}</span>
      </Link>)}
    </nav>
    <div className="console-sidebar-bottom"><span className="account-email">{email || "Your account"}</span><LogoutButton/></div>
  </aside>;
}
