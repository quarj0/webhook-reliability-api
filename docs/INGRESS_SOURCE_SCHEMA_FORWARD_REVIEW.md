# Ingress source schema forward review

This candidate is **not deployment authority or source policy activation**.
It preserves the actual main application behavior and source/route limits.
Do not publish unlimited production pricing or advertise new providers.
The existing main intake, API routes, native setup readiness and worker
authority are unchanged. The stored provider enum matches the reviewed DEV
migration history only; it does not add a provider to the active main registry.

The exact existing DEV ingress migrations 0011–0019 are not rewritten or
renumbered. The three existing reviewed compatibility migrations from
#1240 are byte-identical. A new empty 0020 leaf joins the two histories.
The source-default flag uses a retained database default false so overlapping
old main writers continue recording explicit routes. Existing routes are not
reclassified. Testing rows and the scoped composite foreign keys remain
independent of Production. Reverse migrations refuse loss of classifications.

This is a deliberately schema-first candidate, not a Testing or source-limit
runtime release. Do not install it using a controller that only supports
unconstrained nullable scalar additions. It contains reviewed CreateModel,
AddConstraint, choices-only AlterField, the existing compatible default
AlterField and the exact 0016 scoped foreign-key RunPython, plus no-op
forward/reverse-guard RunPython operations. A separately reviewed revision-
and migration-digest-bound forward installation is required. Never reset or
drop a deployment database to apply this history.

The isolated PostgreSQL fixture evaluates the actual main ingress history
and separate DEV ingress path before applying preserved merge leaves. It
checks historical row identity, old main ORM inserts/deletes, exact retained
source-default classification, partial uniqueness, Testing composite scope
constraints, new ORM account-scoped cascade, stale old-account deletion refusal
when newly activated Testing data exists, and refusal to reverse while
classified rows exist. Old account writers must be retired before Testing
API activation; schema-only rollout has no Testing writes. It is not
a complete DEV runtime or whole-database promotion proof; later releases
must reconcile SAML/Testing runtime, actual restricted Go publisher/lease
authority and all other migration histories. No customer data or provider
traffic is used.
