"use client";

import { useEffect, useState } from "react";

type Notice = {id:string; title:string; message:string; expires_at:string};

export function CustomerAnnouncements() {
  const [notices,setNotices] = useState<Notice[]>([]);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController;
    async function refresh() {
      if (stopped) return;
      if (!document.hidden) {
        controller = new AbortController();
        try {
          const response = await fetch("/api/support/announcements", {cache:"no-store",signal:controller.signal});
          const data = response.ok ? await response.json() : {announcements:[]};
          if (!stopped) setNotices(Array.isArray(data.announcements) ? data.announcements.slice(0,5) : []);
        } catch {
          if (!stopped) setNotices([]);
        }
      }
      if (!stopped) timer = setTimeout(refresh,60000);
    }
    void refresh();
    return () => {stopped=true; clearTimeout(timer); controller?.abort();};
  },[]);
  const visible = notices.filter(notice => Date.parse(notice.expires_at) > Date.now());
  if (!visible.length) return null;
  return <section aria-label="Customer announcements" className="hs-customer-announcements">
    {visible.map(notice => <article key={notice.id} className="hs-customer-announcement">
      <strong>{notice.title}</strong><p>{notice.message}</p>
    </article>)}
  </section>;
}
