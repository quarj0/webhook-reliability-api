# Local preview dashboard gate

The incoming dashboard offers a CLI setup guide only when the explicitly configured HOOKSTRIDE_PUBLIC_API_ORIGIN is exactly the development API (never an inferred request Host), the project role can manage incoming sources, and GET /control/v1/projects/{project}/local-sessions/ confirms availability. Optional read deadline: 1.5 seconds. Session data is not passed to the browser. A disabled, unavailable or malformed response hides the guide without blocking incoming source management.

Commands use the existing CLI development environment and explicit project/source UUIDs. Paused and Go-managed sources, including Shopify, are excluded. No browser-created forwarding sessions, token transfer, public exposure or release claims. The guide requires a CLI build supporting listen, and its source list reflects the current page load.

Backend #354 merged; actual hosted CLI forwarding with a synthetic source remains a separate release gate. Verify role, feature-off behavior, malformed/stalled responses, command copy, source selection, viewport widths, and real signed local delivery before public availability. Do not enable production forwarding.
