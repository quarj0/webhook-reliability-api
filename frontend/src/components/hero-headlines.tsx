"use client";

import { useEffect, useState } from "react";

const headlines = [
  ["Webhook infrastructure", "for both directions."],
  ["Start free.", "Scale on your terms."],
  ["Prepaid pricing.", "No surprise overages."],
  ["Built for failures.", "Ready to recover."],
  ["One event.", "Many destinations."],
] as const;

const dwellMs = 5500;

export function HeroHeadlines() {
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let timer: ReturnType<typeof setInterval> | undefined;
    function synchronize() {
      if (timer !== undefined) clearInterval(timer);
      timer = undefined;
      if (!paused && !motion.matches && !document.hidden) {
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
  }, [paused]);

  return (
    <div className="hero-headlines">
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
      <button
        className="hero-headline-toggle"
        type="button"
        onClick={() => setPaused((value) => !value)}
      >
        {paused ? "Resume headlines" : "Pause headlines"}
      </button>
    </div>
  );
}
