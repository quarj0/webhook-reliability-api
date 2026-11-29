# Active incoming resource capacity

Optional plan-specific per-project limits for active incoming sources and active event routes, independent of event quota and active destinations. Blank leaves the existing behavior unchanged. Paused sources and routes do not consume their own active slots; an active route still counts even when its source or destination is paused. Creating an inactive Stripe source is allowed, but activation must pass source admission. Source creation with a default route checks both allowances before persistence. Reference bindings and registration credentials have separate lifecycles and are not included in this candidate.

The scoped Django control API, API-key serializers, legacy console and approved support actions use the workspace lock before increasing active counts. Existing Go-managed sources and routes written through the Django control API use the same policy. This does not claim coverage of operator SQL/ORM/admin writes or independent Go management writers; audit those before activation. The control source/route list responses add advisory capacity objects or null.

Before any activation, require PostgreSQL concurrency, full control/API-key/console/support regression coverage, Go management path and lock-order audit, combined frontend tests and Codex review. No numeric plan values or production changes are made.
