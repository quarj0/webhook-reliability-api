"""Register a trusted event reference for your app, with one restricted key.

One-time dashboard setup:
  Connections → Connect multiple independent apps securely → Create limited key

Server environment (never put these values in browser/mobile bundles):
  WEBHOOK_API_BASE_URL=https://your-gateway.example
  WEBHOOK_REGISTRATION_KEY=whrr_...   # Scoped to ONE source and ONE destination
  WEBHOOK_EVENT_REFERENCE=your-unique-order-or-subscription-reference
"""

import json
import os
import urllib.request

base = os.environ["WEBHOOK_API_BASE_URL"].rstrip("/")
payload = json.dumps(
    {
        "reference": os.environ["WEBHOOK_EVENT_REFERENCE"],
    }
).encode()
request = urllib.request.Request(
    base + "/control/v2/incoming/register-reference/",
    data=payload,
    headers={
        "Authorization": "Bearer " + os.environ["WEBHOOK_REGISTRATION_KEY"],
        "Content-Type": "application/json",
    },
    method="POST",
)
with urllib.request.urlopen(request, timeout=15) as response:
    print(response.status, response.read().decode())
