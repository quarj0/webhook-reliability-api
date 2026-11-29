# API reference coverage audit

The previous reference contained 48 documented HTTP operations. Comparing both catalog copies, guide examples and the merged backend-dev route registrations and views, this change adds 13 distinct operations for a total of 61 cards. Six existing capabilities (list/create/read/update destinations, rotate destination signing secret, read delivery totals) also have control-token alternatives. Rather than repeat full cards, their exact alternative method/path, role and relevant differences are noted in the original project-key entries. Existing revoke and new permanent delete key operations are different lifecycle actions, and listing versus reading a single resource are distinct API operations.

The mirrored catalogs remain byte-identical. Examples are illustrative, not live responses. The reference excludes private runtime/worker routes, support staff routes, unreleased recovery-alert preferences, unsupported multi-condition/transform editors and development-only local session APIs (covered by the CLI guide). No claim of universal production availability.

CI checks catalog parity, unique method/path keys, required distinct operations and absence of equivalent duplicate cards. This is a curated reference, not an exhaustive count of every registered HTTP handler. Verify API contracts and availability before publication.
