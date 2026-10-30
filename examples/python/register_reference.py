"""Associate a source event reference with one of your destinations.

Call this from a trusted backend *before* creating a shared-provider transaction.
Environment:
  WEBHOOK_API_BASE_URL=https://your-gateway.example
  WEBHOOK_API_KEY=project-key
  WEBHOOK_SOURCE_ID=source-uuid
  WEBHOOK_ENDPOINT_ID=destination-uuid
  WEBHOOK_EVENT_REFERENCE=your-unique-order-or-transaction-reference
"""

import json
import os
import urllib.request

base = os.environ["WEBHOOK_API_BASE_URL"].rstrip("/")
payload = json.dumps({
    "source": os.environ["WEBHOOK_SOURCE_ID"],
    "endpoint": os.environ["WEBHOOK_ENDPOINT_ID"],
    "reference": os.environ["WEBHOOK_EVENT_REFERENCE"],
}).encode()
request = urllib.request.Request(
    base + "/api/v1/reference-bindings/",
    data=payload,
    headers={
        "Authorization": "Bearer " + os.environ["WEBHOOK_API_KEY"],
        "Content-Type": "application/json",
    },
    method="POST",
)
with urllib.request.urlopen(request, timeout=15) as response:
    print(response.status, response.read().decode())
