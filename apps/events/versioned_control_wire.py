"""Observe the actual private control HTTP round trip, never an event or debit."""

import base64
import json
import time
from datetime import datetime
from uuid import uuid4

import anyio
import httpx
from asgiref.sync import async_to_sync
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.destinations.studio_trust import versioned_control_signer

WIRE_CONTRACT = "hookstride.versioned-control-readiness.v1"
WIRE_DOMAIN = b"hookstride:versioned-control-readiness:v1\x00"
WIRE_ORIGIN = "http://hookstride-go-dashboard:8092"
WIRE_PATH = "/internal/v2/dashboard-control/readiness/"
def _client():
    return httpx.AsyncClient(
        timeout=httpx.Timeout(4.0,connect=2.0),follow_redirects=False,trust_env=False,
    )


def prepare_wire_challenge():
    if (
        connection.vendor != "postgresql" or connection.in_atomic_block
        or settings.GO_STUDIO_PRIVATE_ORIGIN != WIRE_ORIGIN
    ):
        return None
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regprocedure('hookstride_data.versioned_private_control_wire_source()')",
            )
            if cursor.fetchone()[0] is None:
                return None
            cursor.execute("SELECT * FROM hookstride_data.versioned_private_control_wire_source()")
            source=cursor.fetchone()
        if source is None:
            return None
        target,manifest,expected_key=source
        key_id,signer=versioned_control_signer()
        if key_id!=expected_key:
            return None
        issued=int(time.time())
        command={
            "contract":WIRE_CONTRACT,"challenge":str(uuid4()),"target":str(target),
            "manifest":manifest,"issued_at":issued,"expires_at":issued+15,
        }
        body=json.dumps(command,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
        proof=base64.urlsafe_b64encode(signer.sign(WIRE_DOMAIN+body)).decode("ascii").rstrip("=")
        return command,body,key_id,proof
    except (DatabaseError,ValueError,TypeError):
        return None


def confirm_wire_receipt(command,key_id,receipt):
    if connection.in_atomic_block or not isinstance(receipt,dict):
        return False
    try:
        if (
            receipt.get("contract")!=WIRE_CONTRACT
            or receipt.get("challenge")!=command["challenge"]
            or receipt.get("target")!=command["target"]
            or receipt.get("manifest")!=command["manifest"]
            or receipt.get("key_id")!=key_id
        ):
            return False
        observed=datetime.fromisoformat(receipt["observed_at"].replace("Z","+00:00"))
        if observed.utcoffset() is None or not 0<=(timezone.now()-observed).total_seconds()<15:
            return False
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.versioned_private_control_wire_confirm(%s,%s,%s,%s,%s)",
                (command["challenge"],command["target"],command["manifest"],key_id,observed),
            )
            return cursor.fetchone()==(True,)
    except (DatabaseError,ValueError,KeyError,TypeError,AttributeError):
        return False


async def _exchange(body,key_id,proof):
    with anyio.fail_after(10.0):
        async with _client() as client:
            async with client.stream(
                "POST",WIRE_ORIGIN+WIRE_PATH,content=body,
                headers={"Content-Type":"application/json","X-Hookstride-Control-Key":key_id,
                         "X-Hookstride-Control-Proof":proof,"Accept-Encoding":"identity"},
            ) as response:
                if (
                    response.status_code!=200
                    or response.headers.get_list("X-Hookstride-Data-Plane")!=["go"]
                    or response.headers.get_list("X-Hookstride-Versioned-Control-V1")!=["1"]
                    or response.headers.get_list("Content-Encoding") not in ([],["identity"])
                ):
                    return None
                data=bytearray()
                async for chunk in response.aiter_raw():
                    if len(data)+len(chunk)>8192:
                        return None
                    data.extend(chunk)
                return json.loads(data)


def refresh_private_control_wire():
    prepared=prepare_wire_challenge()
    if prepared is None:
        return False
    command,body,key_id,proof=prepared
    try:
        receipt=async_to_sync(_exchange)(body,key_id,proof)
        return confirm_wire_receipt(command,key_id,receipt)
    except (httpx.HTTPError,httpx.InvalidURL,ValueError,TypeError,TimeoutError,RecursionError):
        return False
