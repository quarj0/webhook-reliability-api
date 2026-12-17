"use client";

import { useRef, useState } from "react";

export function PublicDeliveryDemo() {
  const [stage, setStage] = useState<0 | 1 | 2>(0);
  const inspector = useRef<HTMLDialogElement>(null);

  return (
    <section className="delivery-preview public-retry-demo" aria-labelledby="retry-demo-title">
      <div className="preview-top">
        <h3 className="preview-kicker" id="retry-demo-title">Interactive delivery demo</h3>
        <span className="preview-live">Simulated</span>
      </div>
      <div className="preview-event">
        <div className="event-icon" aria-hidden="true">↗</div>
        <div><small>EVENT</small><strong>order.paid</strong><span>evt_demo_order_1042</span></div>
      </div>
      <p className="public-demo-status" role="status">
        {stage === 0 ? "Ready to simulate a delivery." : stage === 1
          ? "Attempt 1 · 502 Bad Gateway. Hookstride scheduled a retry."
          : "Attempt 2 · 200 OK. The signed webhook was delivered."}
      </p>
      <div className="public-demo-actions">
        <button className="button button-outline" type="button"
          onClick={() => setStage(stage === 0 ? 1 : stage === 1 ? 2 : 0)}>
          {stage === 0 ? "Simulate delivery" : stage === 1 ? "Advance to retry" : "Reset demo"}
        </button>
        {stage !== 0 && <button className="button button-outline" type="button"
          onClick={() => inspector.current?.showModal()}>Open Delivery Inspector</button>}
      </div>
      <p className="preview-caption">This demo sends no webhooks. Actual retry timing varies.</p>
      <dialog ref={inspector} className="public-demo-drawer" aria-labelledby="public-demo-inspector">
        <form method="dialog" className="public-drawer-heading">
          <h3 id="public-demo-inspector">Delivery Inspector</h3>
          <button className="button button-outline">Close</button>
        </form>
        <p>Sample event: <code>order.paid</code></p>
        <h4>Attempts</h4>
        <ol>
          <li><strong>502 Bad Gateway</strong><p>Destination unavailable. Retry scheduled.</p></li>
          {stage === 2 && <li><strong>200 OK</strong><p>Signed webhook delivered on retry.</p></li>}
        </ol>
      </dialog>
    </section>
  );
}
