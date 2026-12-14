"use client";

import { useEffect, useState } from "react";

const headlines = [
  ["Webhook infrastructure", "for both directions."],
  ["50,000 free events.", "Every month."],
  ["Prepaid pricing.", "No surprise overages."],
  ["Built for failures.", "Ready to recover."],
  ["One event.", "Many destinations."],
] as const;

const dwellMs = 5500;

export function HeroHeadlines() {
  const [index, setIndex] = useState(0);
  const [hovered, setHovered] = useState(false);

  useEffect(() => {
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let timer: ReturnType<typeof setInterval> | undefined;
    function synchronize() {
      if (timer !== undefined) clearInterval(timer);
      timer = undefined;
      if (!hovered && !motion.matches && !document.hidden) {
        timer = setInterval(() => setIndex((current) => (current + 1) % headlines.length), dwellMs);
      }
    }
    synchronize();
    motion.addEventListener("change", synchronize);
    document.addEventListener("visibilitychange", synchronize);
    return () => {
      if (timer !== undefined) clearInterval(timer);
      motion.removeEventListener("change", synchronize);
      document.removeEventListener("visibilitychange", synchronize);
    };
  }, [hovered]);

  return (
    <div className="hero-headlines" onMouseEnter={() => setHovered(true)} onMouseLeave={() => setHovered(false)}>
      <h1>
        <span className="sr-only">Webhook infrastructure for both directions.</span>
        <span className="hero-headline-stack" aria-hidden="true">
          {headlines.map(([first, second], i) => (
            <span key={first} className="hero-headline-slide" data-active={i === index}>
              {first}<br /><em>{second}</em>
            </span>
          ))}
        </span>
      </h1>
    </div>
  );
}
