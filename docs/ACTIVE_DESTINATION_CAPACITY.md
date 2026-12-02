# Active destination capacity

This candidate caps active destinations per project using the workspace's current plan (Team before Flex before Free). Set the optional HOOKSTRIDE_{FREE,TEAM,FLEX}_ACTIVE_DESTINATION_LIMIT in staging to opt in; blank preserves prior behavior and zero blocks new active destinations. No live configuration or price is changed.

Customer create and resume operations share a workspace lock through the destination serializer, including atomic contract provisioning, the API-key endpoint API, the control API, the Django console and approved support actions. Pausing frees a slot; editing and rotating existing destinations remain available. Existing over-cap destinations are not automatically disabled. Direct operator ORM/admin writes are outside this customer API policy and must be audited before enabling limits. The control list emits optional advisory X-Hookstride-Active-Destination-Count and X-Hookstride-Active-Destination-Limit headers across all pages; no credentials or quota values are invented.

Before enabling: run the full Django suite on PostgreSQL, add concurrent last-slot acceptance and support/console/API-key path coverage, check lock ordering with billing and Go management paths, and run combined frontend acceptance. This is not a production rollout.
