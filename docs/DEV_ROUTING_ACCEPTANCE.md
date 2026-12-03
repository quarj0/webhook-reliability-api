# Development routing acceptance

Django is the control plane; Go is the target inbound/outbound data plane. Do not activate the legacy Django event-processing flag to satisfy Go acceptance. The production definitions and the application default remain unchanged. Use the separate Go capability flag only after verifying the deployed Go evaluator and synchronized configuration. Existing environment overrides take precedence. Ingress must already be enabled and its encryption and egress protections configured. The Go runtime must be the only processor for the tested project.

**Blocked:** Steps 2–3 require the Go typed predicate evaluator, control-plane synchronization and reviewed capability activation (#497). Step 4 requires Go delivery-format and preview parity; the legacy Django preview is not acceptance. Do not run these steps against unsupported projects or treat a missing control as a test pass.

After deploying the exact reviewed backend and frontend development heads and satisfying each prerequisite:
1. Confirm migrations, API readiness, and worker health. Use a synthetic project that supports rule-based incoming routing and the supported delivery contract.
2. Confirm the source listing returns advanced_conditions: true. Create all/any conditions through Incoming, and inspect the saved rules. Submit signed synthetic matching and nonmatching events; verify no misroutes, cross-project access or duplicate deliveries.
3. Verify eq on number, boolean, string and null; exists for explicit null and absent fields. Reject invalid structures, overlapping legacy selectors, forbidden paths and over-limit conditions.
4. Configure an envelope, raw JSON and mapped JSON destination; generate a synthetic preview; compare its body with an actual signed delivery, accounting for sample metadata. Verify no preview-side event, delivery, quota debit or saved settings.
5. Verify retries and replay, fan-out, signature verification and authorization. Verify unsupported sources that do not support advanced conditions do not advertise these controls.
6. Go-managed runtime parity remains a separate contract migration: the current Go evaluator uses ANDed string operators and its snapshot sync excludes typed conditions. Go's top-level allowlist/rename format is not the mapped JSON contract. Do not remove compatibility gates before versioned synchronization, exact semantic parity and acceptance tests pass.

Never activate production features based solely on a successful build. Verify the deployed revision and record the browser and delivery acceptance results.
