"""Send a signed custom webhook using only the Python standard library.

Environment:
  WEBHOOK_SOURCE_URL=https://your-gateway/ingest/v1/SOURCE_UUID/
  WEBHOOK_SOURCE_SECRET=the-one-time-secret
"""

import hashlib
import hmac
import json
import os
import time
import urllib.request
import uuid

url = os.environ["WEBHOOK_SOURCE_URL"]
secret = os.environ["WEBHOOK_SOURCE_SECRET"].encode()
stamp = str(int(time.time()))
event = {
    "id": str(uuid.uuid4()),
    "type": "order.created",
    "data": {"order_id": "ord_123", "status": "created"},
}
body = json.dumps(event, separators=(",", ":"), ensure_ascii=False).encode()
signature = hmac.new(secret, stamp.encode() + b"." + body, hashlib.sha256).hexdigest()

request = urllib.request.Request(
    url,
    data=body,
    headers={
        "Content-Type": "application/json",
        "X-Webhook-Timestamp": stamp,
        "X-Webhook-Signature": "sha256=" + signature,
    },
    method="POST",
)
with urllib.request.urlopen(request, timeout=15) as response:
    print(response.status, response.read().decode())
