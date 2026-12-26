#!/usr/bin/env python3
"""Opt-in synthetic delivery: isolated test API key -> owned signed receiver.

The caller must explicitly assert this is a test project and a disposable
test-only receiver. Never run against customer data or production destinations.
"""

import argparse
import hmac
import json
import os
import re
import sys
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from monitor import secure_origin

EVENT_TYPE = "hookstride.synthetic.delivery"
USER_AGENT = "Hookstride-Synthetic-Probe/1"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe_api_origin(value, require_go):
    parsed = urlsplit(value)
    if require_go and parsed.scheme == "https" and parsed.path in ("/go", "/go/"):
        return secure_origin(parsed._replace(path="").geturl()) + "/go"
    if (
        require_go
        and parsed.scheme == "http"
        and parsed.hostname in {"127.0.0.1", "::1"}
        and parsed.port
        and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
        and parsed.path in ("", "/")
    ):
        return value.rstrip("/")
    return secure_origin(value)


def go_response(response, origin=""):
    def values(name):
        if hasattr(response.headers, "get_all"):
            return response.headers.get_all(name) or []
        if hasattr(response.headers, "get_list"):
            return response.headers.get_list(name)
        value = response.headers.get(name)
        return [value] if value is not None else []

    planes = values("X-Hookstride-Data-Plane")
    if planes == ["go"]:
        return True
    releases = values("X-Hookstride-API-Release")
    return (
        not planes
        and origin.removesuffix("/go").rstrip("/") == "https://api.hookstride.com"
        and len(releases) == 1
        and re.fullmatch(r"[0-9a-f]{7}", releases[0]) is not None
    )


def go_is_running(opener, origin):
    try:
        request = Request(
            origin.removesuffix("/go") + "/api/v2/health/",
            headers={"User-Agent": USER_AGENT},
        )
        with opener.open(request, timeout=5) as response:
            if response.status == 200 and go_response(response, origin):
                result = json.loads(response.read(2048))
                return result.get("runtime") == "go" and (
                    response.headers.get("X-Hookstride-Data-Plane") == "go"
                    or (result.get("status") == "ok" and result.get("api_version") == "v2")
                )
    except (URLError, OSError, ValueError, AttributeError):
        pass
    return False


def reconcile_go_event(opener, origin, headers, event_id, destination, probe_id=None):
    request = Request(
        origin.removesuffix("/go") + f"/api/v2/events/{event_id}/",
        headers={**headers, "User-Agent": USER_AGENT},
    )
    try:
        with opener.open(request, timeout=5) as response:
            item = json.loads(response.read(4096))
            record_payload = item.get("payload") or {}
            if (
                response.status != 200 or not go_response(response, origin)
                or item.get("id") != event_id or item.get("endpoint") != destination
                or item.get("event_type") != EVENT_TYPE
                or (probe_id is not None and record_payload.get("probe_id") != probe_id)
            ):
                return "mismatch"
            if item.get("status") == "delivered":
                return "delivered"
            if item.get("status") == "failed":
                return "mismatch"
    except HTTPError as exc:
        if exc.code == 404:
            return "missing"
        if exc.code in (401, 403):
            return "mismatch"
    except (URLError, OSError, ValueError, AttributeError):
        pass
    return "pending"


def acceptance_error_reason(body, headers):
    """Return only fixed diagnostic categories; never emit arbitrary response text."""
    body = body.lower()
    for text, label in (
        ("average request size too large", "proxy_average_request_limit"),
        ("request size too large", "proxy_request_limit"),
        ("upstream request timeout", "upstream_timeout"),
        ("upstream connect error", "upstream_connection"),
        ("upstream overflow", "upstream_overflow"),
        ("error code: 1010", "cloudflare_client_rejected"),
    ):
        if text in body:
            return label
    if headers.get("X-Hookstride-Data-Plane") != "go":
        return "non_go_http_error"
    try:
        item = json.loads(body)
    except ValueError:
        return "unclassified_go_http_error"
    if not isinstance(item, dict) or not isinstance(item.get("detail"), str):
        return "unclassified_go_http_error"
    return {
        "invalid request body": "invalid_request_body",
        "expected a json object": "invalid_json_object",
        "invalid signed event id": "invalid_signed_event_id",
        "invalid event type": "invalid_event_type",
        "destination is unavailable": "destination_unavailable",
        "invalid payload transformation configuration": "invalid_transformation",
        "too many matching destinations": "fanout_limit",
        "payload cannot be stored as json": "payload_storage_rejected",
        "webhook signature rejected": "signature_rejected",
        "invalid api key": "invalid_api_key",
        "request could not be confirmed": "request_unconfirmed",
    }.get(item["detail"], "unclassified_go_http_error")


def send_and_verify(
    api_origin,
    receiver_origin,
    destination_id,
    api_key,
    read_token,
    *,
    poll_seconds=45,
    opener=None,
    sleep=time.sleep,
    require_go=True,
    inbound_source=None,
    inbound_secret=None,
    before_submit=None,
):
    """Never include tokens or provider HTTP responses in errors/return values."""
    if not require_go:
        raise ValueError("Legacy non-Go synthetic probes are retired.")
    api_opener = opener
    if api_opener is None and require_go and urlsplit(api_origin).scheme == "http":
        api_opener = build_opener(ProxyHandler({}), NoRedirect())
    opener = opener or build_opener(NoRedirect())
    api_opener = api_opener or opener
    probe_id = uuid.uuid4().hex
    destination_id = str(uuid.UUID(destination_id))
    payload = {"probe_id": probe_id, "synthetic": True}
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    if inbound_source is None:
        endpoint = "/api/v2/events/"
        event = {
            "endpoint": destination_id,
            "event_type": EVENT_TYPE,
            "payload": payload,
        }
        headers["Authorization"] = "Bearer " + api_key
        headers["Idempotency-Key"] = "synthetic-" + probe_id
    else:
        if not require_go or not inbound_secret:
            raise ValueError("Inbound probes require Go and an isolated source secret.")
        endpoint = f"/ingest/v2/{uuid.UUID(inbound_source)}/"
        event = {"id": probe_id, "type": EVENT_TYPE, **payload}
    body = json.dumps(event, separators=(",", ":")).encode()
    acceptance_confirmed = False
    acceptance_ms = None
    event_id = None
    awaiting_go_record = False

    def outcome(result, stage, **extra):
        return {
            "result": result,
            "stage": stage,
            "acceptance_confirmed": acceptance_confirmed,
            "acceptance_ms": acceptance_ms,
            "probe_id": probe_id,
            "event_id": event_id,
            **extra,
        }

    if require_go and not go_is_running(api_opener, api_origin):
        return outcome("failed", "go_runtime")
    if before_submit is not None:
        before_submit()
    if inbound_source is not None:
        stamp = str(int(time.time()))
        signature = hmac.digest(inbound_secret.encode(), stamp.encode() + b"." + body, "sha256")
        headers["X-Webhook-Timestamp"] = stamp
        headers["X-Webhook-Signature"] = "sha256=" + signature.hex()
    req = Request(
        api_origin.removesuffix("/go") + endpoint, data=body, headers=headers, method="POST"
    )
    submitted = time.monotonic()
    try:
        with api_opener.open(req, timeout=10) as response:
            # A rejected or redirected submission is never an acceptance,
            # even when the response was generated by an edge proxy.
            if response.status not in (200, 201):
                return outcome("failed", "acceptance", http_status=response.status)
            if require_go and not go_response(response, api_origin):
                return outcome("failed", "go_runtime")
            item = json.loads(response.read(4096))
            accepted_id = str(uuid.UUID(item["id"]))
            if inbound_source is None:
                event_id = accepted_id
            elif (
                item.get("routed") != 1
                or item.get("event_type") != EVENT_TYPE
                or item.get("duplicate") is not False
            ):
                return outcome("failed", "inbound_routing")
            acceptance_confirmed = True
            acceptance_ms = round((time.monotonic() - submitted) * 1000, 2)
    except HTTPError as exc:
        reason = acceptance_error_reason(
            exc.read(2048).decode("utf-8", errors="replace"), exc.headers or {}
        )
        return outcome("failed", "acceptance", http_status=exc.code, http_error_reason=reason)
    except URLError, OSError, ValueError, KeyError, TypeError:
        # A lost acceptance response does not prove the event was rejected.
        # The private receiver can independently confirm this random probe.
        pass

    deadline = time.monotonic() + poll_seconds
    while time.monotonic() < deadline:
        req = Request(
            receiver_origin + "/receipts/" + probe_id,
            headers={
                "Authorization": "Bearer " + read_token,
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with opener.open(req, timeout=5) as response:
                if response.status == 200:
                    payload = json.loads(response.read(2048))
                    received_id = str(uuid.UUID(payload.get("event_id", "")))
                    if payload.get("received") is True and (
                        received_id == event_id
                        or (
                            (inbound_source is not None or not acceptance_confirmed)
                            and payload.get("verified") is True
                        )
                    ):
                        if payload.get("verified") is not True:
                            return outcome("failed", "receipt_mismatch")
                        event_id = received_id
                        record = reconcile_go_event(
                            api_opener, api_origin, {"Authorization": "Bearer " + api_key},
                            received_id, destination_id,
                            probe_id=probe_id if inbound_source is not None else None,
                        )
                        if record == "delivered":
                            return outcome("delivered", "go_reconciled")
                        if record in {"missing", "mismatch"}:
                            return outcome("failed", "go_record_" + record)
                        awaiting_go_record = True
                    else:
                        return outcome("failed", "receipt_mismatch")
        except HTTPError as exc:
            if exc.code != 404:
                return outcome("failed", "receiver_lookup")
        except URLError, OSError, ValueError, TypeError:
            return outcome("unknown", "receiver_lookup")
        sleep(min(2, max(0, deadline - time.monotonic())))
    # A 45s timeout does not necessarily mean terminal failure: normal retries
    # can later succeed. Record an unknown result, never a fabricated failure.
    if awaiting_go_record:
        return outcome("unknown", "go_record_pending")
    return outcome(
        "unknown", "pending_delivery" if acceptance_confirmed else "ambiguous_acceptance"
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--api-origin", required=True)
    p.add_argument("--receiver-origin", required=True)
    p.add_argument("--destination", required=True)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--confirm-test-project", action="store_true")
    p.add_argument("--poll-seconds", type=int, default=45)
    p.add_argument("--require-go", action="store_true", default=True,
                   help="Go v2 runtime verification is mandatory.")
    args = p.parse_args(argv)
    if not args.execute:
        print(
            "Dry run: no event submitted. "
            "Use --execute --confirm-test-project for isolated staging."
        )
        return 0
    if not args.confirm_test_project:
        p.error("Must explicitly confirm the project and receiver are test-only.")
    api_key = os.getenv("HOOKSTRIDE_TEST_API_KEY", "")
    receipt_key = os.getenv("HOOKSTRIDE_TEST_RECEIPT_TOKEN", "")
    if not api_key.startswith("whrk_") or len(receipt_key) < 32:
        p.error("Set isolated HOOKSTRIDE_TEST_API_KEY and HOOKSTRIDE_TEST_RECEIPT_TOKEN.")
    if args.poll_seconds < 1 or args.poll_seconds > 120:
        p.error("--poll-seconds must be between 1 and 120")
    try:
        api_origin = probe_api_origin(args.api_origin, args.require_go)
        receiver_origin = secure_origin(args.receiver_origin)
    except ValueError:
        p.error("Use HTTPS origins or an explicit loopback Go API address with --require-go.")
    result = send_and_verify(
        api_origin,
        receiver_origin,
        args.destination,
        api_key,
        receipt_key,
        poll_seconds=args.poll_seconds,
        require_go=args.require_go,
    )
    print(json.dumps(result, sort_keys=True))
    return 0 if result["result"] == "delivered" else 1


if __name__ == "__main__":
    sys.exit(main())
