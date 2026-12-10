"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { guidePath } from "@/lib/acquisition";
import styles from "./public-explore-nav.module.css";

const exploreLinks = [
  { href: "/security", label: "Security model" },
  { href: "/compare", label: "Compare webhook infrastructure" },
  { href: "/use-cases", label: "Webhook use cases" },
  { href: "/tools", label: "Free developer tools" },
  { href: guidePath, label: "At-least-once delivery guide" },
];

export function PublicExploreNav() {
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
      <summary ref={trigger} className={styles.trigger}>Explore</summary>
      <ul className={styles.links}>
        {exploreLinks.map(({ href, label }) => (
          <li key={href}>
            <Link href={href} onNavigate={() => {
              if (disclosure.current) disclosure.current.open = false;
            }}>
              {label}
            </Link>
          </li>
        ))}
      </ul>
    </details>
  );
}
