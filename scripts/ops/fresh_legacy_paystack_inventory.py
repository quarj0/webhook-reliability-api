"""Scoped read-only Paystack verification for exact existing legacy charge rows.

Only GET transaction/verify and transaction-scoped GET refund. Never call
application settlement helpers, print references/payment instruments or write.
"""

import argparse
import hashlib
import json
import logging
import re
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime

BASE = "https://api.paystack.co"
REFERENCE = re.compile(r"whr_[a-f0-9]{32}")
HEX = re.compile(r"[a-f0-9]{64}")
CURRENCY = re.compile(r"[A-Z]{3}")
LOCAL_STATES = {"pending", "succeeded", "failed", "abandoned", "refunded"}
PROVIDER_STATES = {
    "abandoned",
    "failed",
    "ongoing",
    "pending",
    "processing",
    "queued",
    "reversed",
    "success",
}
REFUND_STATES = {"pending", "processing", "needs-attention", "failed", "processed"}
NONFINAL = {"ongoing", "pending", "processing", "queued"}
MAX_RESPONSE = 1024 * 1024


class Refused(ValueError):
    """Fixed safe error, never includes reference or response text."""


class DuplicateProviderIdentity(Refused):
    pass


class ProviderUnavailable(Refused):
    def __init__(self, category, stop=False):
        self.category = category
        self.stop = stop
        super().__init__("Paystack read not verified")


def require(value):
    if not value:
        raise Refused("Read-only provider inventory refused")


def key_mode(secret):
    require(
        isinstance(secret, str) and re.fullmatch(r"sk_(?:live|test)_[A-Za-z0-9_-]{8,200}", secret)
    )
    return "live" if secret.startswith("sk_live_") else "test"


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def no_nonfinite(_):
    raise Refused("Invalid provider JSON")


def integer(value, minimum=0):
    require(type(value) is int and minimum <= value < 2**63)
    return value


def safe_get(client, *, reference=None, transaction_id=None, page=1):
    """No generic URL/method input; only two fixed authorized GET paths."""
    import httpx

    require((reference is None) != (transaction_id is None))
    if reference is not None:
        require(REFERENCE.fullmatch(reference))
        target, params = BASE + "/transaction/verify/" + reference, None
    else:
        require(integer(transaction_id, 1) and type(page) is int and 1 <= page <= 2)
        target, params = (
            BASE + "/refund",
            {
                "transaction": str(transaction_id),
                "perPage": 50,
                "page": page,
            },
        )
    try:
        with client.stream("GET", target, params=params) as response:
            if response.status_code in (401, 403):
                raise ProviderUnavailable("authentication_denied", True)
            if response.status_code == 429:
                raise ProviderUnavailable("rate_limited", True)
            if response.status_code in (400, 404):
                # A reference absent in the currently configured domain is
                # not evidence it cannot settle in the other domain.
                raise ProviderUnavailable("not_verified_in_configured_domain")
            if response.status_code != 200:
                raise ProviderUnavailable("provider_unavailable", True)
            require(response.headers.get("content-type", "").split(";")[0] == "application/json")
            payload = bytearray()
            for block in response.iter_bytes(chunk_size=8192):
                require(len(payload) + len(block) <= MAX_RESPONSE)
                payload.extend(block)
            document = json.loads(payload, object_pairs_hook=unique, parse_constant=no_nonfinite)
            require(isinstance(document, dict) and document.get("status") is True)
            return document
    except httpx.RequestError:
        raise ProviderUnavailable("transport_unavailable", True) from None
    except (KeyError, TypeError, UnicodeError, RecursionError, json.JSONDecodeError):
        raise Refused("Unrecognized provider response") from None


def verify_charge(document, row, mode):
    reference, _, amount, currency, _, _ = row
    data = document["data"]
    require(isinstance(data, dict))
    require(data.get("reference") == reference and data.get("domain") == mode)
    require(integer(data.get("amount"), 1) == amount and data.get("currency") == currency)
    status = data.get("status")
    require(status in PROVIDER_STATES)
    return status, integer(data.get("id"), 1)


def refund_counts(client, transaction_id, amount, currency, mode):
    seen = set()
    counts = Counter()
    refunded_amount = 0
    for page in (1, 2):
        document = safe_get(client, transaction_id=transaction_id, page=page)
        rows = document.get("data")
        require(isinstance(rows, list) and len(rows) <= 50)
        for item in rows:
            require(isinstance(item, dict))
            identity = integer(item.get("id"), 1)
            require(identity not in seen and integer(item.get("transaction"), 1) == transaction_id)
            require(item.get("domain") == mode and item.get("currency") == currency)
            value = integer(item.get("amount"), 1)
            require(value <= amount and item.get("status") in REFUND_STATES)
            seen.add(identity)
            counts[item["status"]] += 1
            if item["status"] == "processed":
                refunded_amount += value
        require(refunded_amount <= amount)
        if len(rows) < 50:
            # A documented short page completes this scoped read. If metadata
            # indicates more pages nevertheless, refuse instead of guessing.
            meta = document.get("meta")
            if meta is not None:
                require(isinstance(meta, dict))
                pages = meta.get("pageCount")
                if pages is not None:
                    require(integer(pages) <= page)
            return dict(counts), refunded_amount
    raise Refused("Refund inventory exceeds reviewed pagination bound")


def snapshot(connection, atomic, db, expected_oid, expected_server, expected_count):
    require(connection.vendor == "postgresql")
    with atomic(durable=True), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '10s'")
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL search_path = pg_catalog, public, pg_temp")
        cursor.execute("SET LOCAL row_security = off")
        cursor.execute(
            """SELECT current_database(), current_setting('transaction_read_only'), oid::bigint
            FROM pg_database WHERE datname=current_database()"""
        )
        require(cursor.fetchone() == (db, "on", expected_oid))
        require(connection.connection.pgconn.ssl_in_use)
        info = connection.connection.info
        server = hashlib.sha256(
            json.dumps([info.host, info.port], separators=(",", ":")).encode()
        ).hexdigest()
        require(server == expected_server and info.dbname == db)
        cursor.execute(
            """SELECT count(*) FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname=ANY(%s)""",
            (["controlplane_billingrecord", "controlplane_projectsubscription"],),
        )
        require(cursor.fetchone() == (2,))
        # Minimized exact scope: no email, provider instrument, payload or
        # subscription metadata returned. Never include refs in output.
        cursor.execute(
            """SELECT external_id,provider,amount_minor,currency,status,credits_granted
            FROM public.controlplane_billingrecord ORDER BY external_id,provider LIMIT %s""",
            (expected_count + 1,),
        )
        rows = cursor.fetchall()
        require(len(rows) == expected_count and len({(r[0], r[1]) for r in rows}) == expected_count)
        cursor.execute(
            """SELECT count(*) FILTER (WHERE plan_code<>'free'
                AND status NOT IN ('cancelled','inactive')),
            count(*) FILTER (WHERE plan_code='flex' AND CASE
                WHEN coalesce(metadata->>'flex_credits','') ~ '^[0-9]{1,18}$'
                THEN (metadata->>'flex_credits')::numeric>0 ELSE false END),
            count(*) FILTER (WHERE plan_code='flex' AND metadata ? 'flex_credits' AND
                coalesce(metadata->>'flex_credits','') !~ '^[0-9]{1,18}$')
            FROM public.controlplane_projectsubscription"""
        )
        entitlements = tuple(integer(v) for v in cursor.fetchone())
        return rows, entitlements


def summarize(rows, local_entitlements, mode, client):
    groups = defaultdict(lambda: {"count": 0, "amount_minor_total": 0})
    outcomes = Counter()
    refunds = Counter()
    refunded = Counter()
    provider_reads_attempted = 0
    seen_provider_ids = set()
    stop = False
    for row in rows:
        reference, provider, amount, currency, local_state, grant = row
        valid_amount = type(amount) is int and 0 < amount < 2**63
        valid_currency = isinstance(currency, str) and bool(CURRENCY.fullmatch(currency))
        local_state = local_state if local_state in LOCAL_STATES else "unknown"
        domain, observed = "unverified", "unverified"
        if stop:
            outcomes["not_attempted_after_provider_refusal"] += 1
        elif provider != "direct":
            outcomes["other_provider_not_sent_to_paystack"] += 1
        elif not (
            isinstance(reference, str)
            and REFERENCE.fullmatch(reference)
            and valid_amount
            and valid_currency
            and local_state != "unknown"
            and (grant is None or type(grant) is int and 0 <= grant < 2**63)
        ):
            outcomes["unrecognized_local_charge_not_sent"] += 1
        else:
            provider_reads_attempted += 1
            try:
                observed, identity = verify_charge(safe_get(client, reference=reference), row, mode)
                if identity in seen_provider_ids:
                    # Refuse the entire report: a previously counted monetary
                    # identity cannot be trusted as a separate transaction.
                    raise DuplicateProviderIdentity("Duplicate provider transaction identity")
                seen_provider_ids.add(identity)
                domain = mode
                outcomes["verified_transactions"] += 1
                if observed in NONFINAL:
                    outcomes["possible_late_settlement"] += 1
                elif observed == "success":
                    outcomes["successful_" + mode] += 1
                    if local_state != "succeeded":
                        outcomes["successful_but_local_not_settled"] += 1
                elif observed == "reversed":
                    outcomes["reversal_requires_refund_or_dispute_review"] += 1
                elif local_state in ("succeeded", "refunded"):
                    outcomes["provider_local_status_conflict"] += 1
                if observed in ("success", "reversed"):
                    try:
                        refund_statuses, total = refund_counts(
                            client, identity, amount, currency, mode
                        )
                        refunds.update(refund_statuses)
                        refunded[currency] += total
                    except ProviderUnavailable as exc:
                        outcomes["refund_lookup_not_verified"] += 1
                        outcomes[exc.category] += 1
                        stop = exc.stop
                    except (Refused, KeyError, TypeError):
                        outcomes["refund_lookup_not_verified"] += 1
            except DuplicateProviderIdentity:
                raise
            except ProviderUnavailable as exc:
                outcomes[exc.category] += 1
                stop = exc.stop
            except (Refused, KeyError, TypeError):
                outcomes["provider_charge_details_mismatch_or_unrecognized"] += 1
        key = (domain, local_state, observed, currency if valid_currency else "unknown")
        groups[key]["count"] += 1
        groups[key]["amount_minor_total"] += amount if valid_amount else 0
    return {
        "kind": "legacy-exact-reference-paystack-read-only-inventory",
        "observed_at": datetime.now(UTC).isoformat(),
        "configured_key_domain": mode,
        "local_charge_rows": len(rows),
        "provider_transactions_attempted": provider_reads_attempted,
        "aggregate_charge_groups": [
            dict(
                domain=key[0], local_status=key[1], provider_status=key[2], currency=key[3], **group
            )
            for key, group in sorted(groups.items())
        ],
        "outcomes": dict(outcomes),
        "verified_refunds_by_status": dict(refunds),
        "verified_processed_refund_amount_minor_by_currency": dict(refunded),
        "local_nonfree_subscriptions": local_entitlements[0],
        "local_flex_positive_credit_subscriptions": local_entitlements[1],
        "local_invalid_flex_credit_metadata": local_entitlements[2],
        "independent_disputes_other_domain_and_callback_review_required": True,
        "provider_mutation_performed": False,
        "local_settlement_performed": False,
        "authorizes_cutover": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-database", required=True)
    parser.add_argument("--expected-oid", required=True, type=int)
    parser.add_argument("--expected-server-pin", required=True)
    parser.add_argument("--expected-charge-count", required=True, type=int)
    parser.add_argument("--confirm", required=True)
    args = parser.parse_args()
    # Provider clients may log URLs including refs. Disable all logging before
    # loading app/config and never print an exception, response or credentials.
    logging.disable(logging.CRITICAL)
    try:
        require(args.confirm == "owner-approved-exact-paystack-read-only-status-only")
        require(0 < args.expected_charge_count <= 32 and integer(args.expected_oid, 1))
        require(HEX.fullmatch(args.expected_server_pin))
        import os

        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
        import django
        import httpx

        django.setup()
        logging.disable(logging.CRITICAL)
        from django.conf import settings
        from django.db import connection, transaction

        secret = settings.PAYSTACK_SECRET_KEY
        mode = key_mode(secret)
        parameters = (
            connection,
            transaction.atomic,
            args.expected_database,
            args.expected_oid,
            args.expected_server_pin,
            args.expected_charge_count,
        )
        rows, entitlements = snapshot(*parameters)
        # Fixed trusted TLS origin; don't trust ambient proxy/CA/key env or
        # redirect. Secret stays in this already-authorized app process.
        with httpx.Client(
            headers={"Authorization": "Bearer " + secret, "Accept": "application/json"},
            timeout=httpx.Timeout(12, connect=5),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            result = summarize(rows, entitlements, mode, client)
        require(snapshot(*parameters) == (rows, entitlements))
        print(json.dumps(result, sort_keys=True))
    except Exception:  # noqa: BLE001 -- do not leak private provider/DB error
        print(
            "Read-only exact provider status inventory refused; no settlement performed.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
