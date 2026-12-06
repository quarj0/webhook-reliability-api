# Included notification limits

Configure an eligible project's included alerts per hour in Delivery Alerts. The chosen limit applies to the current UTC hour without resetting earlier reservations. Paid projects have no monthly cap on included alerts. Free projects retain their fixed allowance. Included alerts are separate from event credits and any optional prepaid notification credits.

Application workers serialize admission with a workspace lock and record reservations in durable UTC-hour counters. Turning off a rule or channel is a workspace owner's choice, not a deployment setting. The staging Compose manifests and application settings no longer expose the two old workspace alert-cap overrides. Internal regression fixtures can still inject a ceiling to test accounting, not as a supported rollout mechanism.

Removing a saved deployment variable does not update a running API or worker. Verify both after the next reviewed staging release. Do not copy settings or database credentials into logs or chat.
