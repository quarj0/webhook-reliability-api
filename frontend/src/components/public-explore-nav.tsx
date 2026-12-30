"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { guidePath } from "@/lib/acquisition";
import styles from "./public-explore-nav.module.css";

interface NavLinkItem {
  href: string;
  label: string;
  description?: string;
}

const PRODUCT_LINKS: NavLinkItem[] = [
  { href: "/how-it-works", label: "How it works", description: "Delivery lifecycle & architecture" },
  { href: "/integrations", label: "100+ native sources", description: "Browse the catalog and setup guidance" },
  { href: "/use-cases", label: "Use cases", description: "SaaS, commerce, payments & workflows" },
  { href: "/#compare", label: "Compare", description: "Hookstride vs Svix, Hookdeck & Hook0" },
  { href: "/compare", label: "Detailed comparisons", description: "Individual comparisons and build vs. buy" },
];

const DEVELOPER_LINKS: NavLinkItem[] = [
  { href: "/docs", label: "Documentation", description: "Guides, quickstarts & SDKs" },
  { href: "/docs/reference", label: "API v2 Reference", description: "Endpoint details and request examples" },
  { href: "/docs/performance", label: "Intake performance", description: "Benchmark methodology and limitations" },
  { href: "/tools", label: "Developer tools", description: "Signature verifier, validator & calculators" },
  { href: "/security", label: "Security model", description: "HMAC signing, rotation & SSRF defense" },
  { href: guidePath, label: "Delivery & idempotency guide", description: "At-least-once delivery best practices" },
  { href: "/support", label: "Support", description: "Help center & AI assistant" },
];

function NavFlyout({
  label,
  links,
}: {
  label: string;
  links: NavLinkItem[];
}) {
  const disclosure = useRef<HTMLDetailsElement>(null);
  const trigger = useRef<HTMLElement>(null);

  useEffect(() => {
    function closeOutside(event: PointerEvent) {
      const element = disclosure.current;
      if (element?.open && event.target instanceof Node && !element.contains(event.target)) {
        element.open = false;
      }
    }

    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, []);

  return (
    <details
      ref={disclosure}
      className={styles.disclosure}
      onBlur={(event) => {
        if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget)) {
          event.currentTarget.open = false;
        }
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape" && event.currentTarget.open) {
          event.preventDefault();
          event.currentTarget.open = false;
          trigger.current?.focus();
        }
      }}
    >
      <summary ref={trigger} className={styles.trigger}>
        {label}
      </summary>
      <ul className={styles.links}>
        {links.map(({ href, label: linkLabel, description }) => (
          <li key={href}>
            <Link
              href={href}
              onNavigate={() => {
                if (disclosure.current) disclosure.current.open = false;
              }}
            >
              <span className={styles.linkTitle}>{linkLabel}</span>
              {description ? (
                <span className={styles.linkDesc}>{description}</span>
              ) : null}
            </Link>
          </li>
        ))}
      </ul>
    </details>
  );
}

export function PublicProductNav() {
  return <NavFlyout label="Product" links={PRODUCT_LINKS} />;
}

export function PublicDevelopersNav() {
  return <NavFlyout label="Developers" links={DEVELOPER_LINKS} />;
}

export function PublicExploreNav() {
  return (
    <NavFlyout
      label="Explore"
      links={[...PRODUCT_LINKS, ...DEVELOPER_LINKS]}
    />
  );
}
