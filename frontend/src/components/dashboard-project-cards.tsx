import Link from "next/link";
import type { ReactNode } from "react";

export function DashboardProjectListHeader({ title, description, action, titleLevel = 2 }: {
  title: string; description: string; action?: ReactNode; titleLevel?: 1 | 2;
}) {
  return <header className="hs-project-list-header">
    <div>{titleLevel === 1 ? <h1>{title}</h1> : <h2>{title}</h2>}<p>{description}</p></div>
    {action}
  </header>;
}

export function DashboardProjectCard({ name, environment, identifier, context, action, mainHref, active, metadata }: {
  name: string; environment: string; identifier?: ReactNode; context?: ReactNode; action?: ReactNode;
  mainHref?: string; active?: boolean; metadata: [ReactNode, ReactNode];
}) {
  const identity = <div className="hs-project-card-title">
    <h3>{name}</h3><small>{environment}</small>
  </div>;
  return <article className="hs-project-reference-card setup-step" data-selected={active || undefined}>
    <div className="hs-project-reference-card-head">
      <div>{mainHref ? <Link href={mainHref} className="block">{identity}{context}<span className="step-link">Open project →</span></Link> : identity}{identifier}</div>
      {action}
    </div>
    <div className="hs-project-reference-stats">
      <div>{metadata[0]}</div><div>{metadata[1]}</div>
    </div>
  </article>;
}
