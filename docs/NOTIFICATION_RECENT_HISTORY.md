# Recent notification history

The owner-only activity endpoint includes an optional recent list for the same
UTC reporting window. It returns at most 25 failure and recovery outbox rows,
ordered newest first, plus a truncation indicator. It exposes only notification
ID, reserved channel, type, status, attempts and timestamps. No recipient,
receiver URL, credential, response, event payload or customer message is read
or returned. The frontend supports older activity responses without this field.
This list is not a full historical export or a record of test sends.
