# Database-only Testing simulation receipt (dormant)

This prerequisite produces a durable metadata-only simulation outcome. It
never receives a webhook body, signature, signing key, destination, or URL,
never dispatches a task, and does not create a Production event, route, or
allowance debit. "Simulated" is not a delivery success.

An active authenticated owner/admin, live deployment binding, and exact
canonical Testing workspace/project are required on every read or write.
A single project/binding lock serializes duplicate IDs and the finite
250 recently retained simulations per project. An exact 48-hour window,
independent of Production plan, gates all reads and cursor continuation.
Reads do not extend expiry. The next submission removes expired metadata
under the same project lock; time-expired metadata for inactive projects is
not automatically deleted, and a separately scoped scheduled purge must
be commissioned before launch. No customer payload is retained here.

Nothing here exposes an HTTP API, provisions a Testing project, relaxes the
Production project fence, enables a runtime, or makes a provider available.
A reviewed project lifecycle and isolated HTTP boundary, Testing-only CRUD,
simulation delivery attempt history with a production runtime unable to
read/write it, and multi-session signed-in acceptance remain separate.
The project and membership locks are existing local Django authority, not a
cross-store revocation guarantee for future provider callback publishing.
