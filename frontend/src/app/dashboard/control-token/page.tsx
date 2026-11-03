import Link from "next/link";

export default function ControlTokenPage() {
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link className="workspace-back" href="/dashboard">
            ← Overview
          </Link>
          <p className="kicker">SECURITY &amp; INTEGRATIONS</p>
          <h1>Control API access</h1>
        </div>
        <span className="workspace-badge">MFA verification required</span>
      </header>
      <section className="workspace-card" style={{ maxWidth: 790 }}>
        <div className="workspace-card-head">
          <div>
            <h2>Generate a management token</h2>
            <p>Only use this token in a trusted backend or secrets manager.</p>
          </div>
        </div>
        <div className="workspace-note">
          Each token is shown only once. You must complete MFA in this browser
          session before generating one. Never put it in frontend JavaScript,
          client-side code or a mobile app.
        </div>
        <p
          className="inline-error"
          id="management-token-error"
          role="alert"
          aria-live="assertive"
          hidden
        ></p>
        <div id="management-token-form" className="workspace-actions">
          <button
            type="button"
            className="workspace-button"
            data-hs-issue-token=""
          >
            Generate management token →
          </button>
        </div>
        <section
          id="management-token-display"
          aria-label="One-time management token"
          hidden
        >
          <h3>Your new token</h3>
          <p>Copy this secret now. You cannot view it again.</p>
          <code
            className="workspace-secret"
            id="management-token-output"
          ></code>
          <div className="workspace-actions">
            <button
              type="button"
              className="workspace-button"
              data-copy="management-token-output"
            >
              Copy token
            </button>
            <Link
              className="workspace-button workspace-button-alt"
              href="/dashboard"
            >
              Done →
            </Link>
          </div>
        </section>
      </section>
      <Link className="workspace-back" href="/docs#control">
        Control API documentation ↗
      </Link>
    </div>
  );
}
