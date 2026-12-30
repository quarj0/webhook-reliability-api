"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import styles from "./cookie-notice.module.css";

const NOTICE_KEY = "hookstride-cookie-notice-v1";

export function CookieNotice() {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    /* eslint-disable react-hooks/set-state-in-effect -- Browser storage is only available after hydration. */
    try {
      setVisible(window.localStorage.getItem(NOTICE_KEY) !== "acknowledged");
    } catch {
      // Browsers may disable storage. The information remains accessible.
      setVisible(true);
    }
    /* eslint-enable react-hooks/set-state-in-effect */
  }, []);

  function acknowledge() {
    try {
      window.localStorage.setItem(NOTICE_KEY, "acknowledged");
    } catch {
      // Dismiss for this page without depending on storage availability.
    }
    setVisible(false);
  }

  if (!visible) return null;

  return (
    <aside
      className={styles.notice}
      aria-label="Cookie information"
      data-cookie-notice
    >
      <div className={styles.inner}>
        <p>
          Hookstride uses essential cookies to keep sign-in secure and browser
          storage to remember this notice acknowledgement. We do not currently use
          advertising cookies. <Link href="/cookies">How storage works</Link>
        </p>
        <button type="button" onClick={acknowledge}>
          Got it
        </button>
      </div>
    </aside>
  );
}
