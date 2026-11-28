"use client";

import { useEffect, useRef, useState } from "react";

const statusUrl = "https://status.hookstride.com/";
const channel = "hookstride-status-announcement";

// Run the vendor script in an opaque-origin frame, never in the application
// document. Only plain announcement text crosses the frame boundary.
const widgetDocument = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' https://incidents.betterstack.com https://uptime.betterstack.com; connect-src https://incidents.betterstack.com https://uptime.betterstack.com https://hookstride.betteruptime.com https://status.hookstride.com; style-src 'unsafe-inline'; img-src data: https://incidents.betterstack.com https://uptime.betterstack.com; form-action 'none'; base-uri 'none'">
</head><body>
<script>
(function () {
  function publish() {
    var banner = document.querySelector(".betteruptime-announcement");
    var message = banner && banner.querySelector(".betteruptime-announcement__message");
    var visible = banner && message && !banner.hidden &&
      getComputedStyle(banner).display !== "none" &&
      getComputedStyle(banner).visibility !== "hidden";
    var text = visible ? message.textContent.trim().slice(0, 1000) : "";
    parent.postMessage({ type: "hookstride-status-announcement", text: text }, "*");
  }
  new MutationObserver(publish).observe(document.body, {
    childList: true, subtree: true, characterData: true, attributes: true
  });
  window.addEventListener("message", function (event) {
    if (event.source === parent && event.data === "hookstride-status-announcement") publish();
  });
  window.addEventListener("load", publish);
})();
</script>
<script src="https://incidents.betterstack.com/widgets/announcement.js" data-id="273265" async="async" type="text/javascript"></script>
</body></html>`;

export function StatusAnnouncement() {
  const frame = useRef<HTMLIFrameElement>(null);
  const [message, setMessage] = useState("");

  useEffect(() => {
    function receive(event: MessageEvent) {
      if (
        event.source !== frame.current?.contentWindow ||
        event.origin !== "null"
      )
        return;
      const data = event.data;
      if (data?.type !== channel || typeof data.text !== "string") return;
      setMessage(data.text.trim().slice(0, 1000));
    }
    window.addEventListener("message", receive);
    frame.current?.contentWindow?.postMessage(channel, "*");
    return () => window.removeEventListener("message", receive);
  }, []);

  return (
    <>
      <iframe
        ref={frame}
        title="Status announcement provider"
        aria-hidden="true"
        tabIndex={-1}
        sandbox="allow-scripts"
        referrerPolicy="no-referrer"
        srcDoc={widgetDocument}
        onLoad={() => frame.current?.contentWindow?.postMessage(channel, "*")}
        style={{
          position: "absolute",
          width: 1,
          height: 1,
          border: 0,
          opacity: 0,
          pointerEvents: "none",
        }}
      />
      {message && (
        <div
          role="status"
          className="status-announcement"
          style={{
            background: "#172532",
            color: "#fff",
            padding: "10px 20px",
            textAlign: "center",
            fontSize: 14,
            lineHeight: 1.5,
            overflowWrap: "anywhere",
          }}
        >
          {message}{" "}
          <a
            href={statusUrl}
            style={{
              color: "#ffae93",
              textDecoration: "underline",
              fontWeight: 600,
            }}
          >
            View status
          </a>
        </div>
      )}
    </>
  );
}
