"""Disposable exact role commissioning for full same-DB billing QA only."""

import base64
import json
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlencode

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from psycopg import connect

from apps.billing.runtime_install_manifest import ROLE_SIGNATURES

RUNTIME_TABLES={
    "outbound":"event_plan_outbound_runtime",
    "inbound":"event_plan_inbound_runtime",
    "event_scope":"event_plan_scope_publisher_runtime",
    "custom_scope":"custom_scope_publisher_runtime",
}
PASSWORD="synthetic-full-billing-qa-only"


class FullBillingQA:
    def __init__(self,test,manifest):
        self.test=test
        self.manifest=manifest
        cfg=connection.settings_dict
        test.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"),"github-hosted")
        test.assertEqual(cfg["HOST"],"127.0.0.1")
        test.assertEqual(int(cfg["PORT"]),55432)
        test.assertTrue(cfg["NAME"].startswith("test_hookstride_ci"))
        self.roles={kind:"billing_full_qa_"+kind for kind in ROLE_SIGNATURES}
        self.roles.update(router="event_plan_router_fixture",outbound="event_plan_outbound_fixture")
        self.legacy="billing_full_qa_legacy_delivery"
        self.created=[]
        test.addCleanup(self.cleanup)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            )
            self.target=cursor.fetchone()[0]
            for login in (*self.roles.values(),self.legacy):
                cursor.execute(f"CREATE ROLE {login} LOGIN NOINHERIT PASSWORD '{PASSWORD}'")
                self.created.append(login)
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
            for kind,signatures in ROLE_SIGNATURES.items():
                login=self.roles[kind]
                for signature in (*signatures,"versioned_billing_connection_identity()"):
                    cursor.execute(
                        f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {login}",
                    )
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_connection_pin
                   (singleton,base_login_oid,target_id,runtime_manifest_digest,database_oid,
                    system_identifier_sha256,server_address,server_port,commissioning_until)
                   SELECT true,%s::regrole::oid,%s,%s,d.oid,
                    encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'),
                    inet_server_addr(),inet_server_port(),clock_timestamp()+interval '1 hour'
                   FROM pg_database d CROSS JOIN pg_control_system() c
                   WHERE d.datname=current_database()""",
                (self.roles["base"],self.target,manifest),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_router_runtime
                   VALUES(true,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour',
                          clock_timestamp()-interval '1 second')""",
                (self.roles["router"],self.target,manifest),
            )
            for kind,login in self.roles.items():
                if kind in {"base","router"}:
                    continue
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                       VALUES(%s,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour')""",
                    (kind,login,self.target,manifest),
                )
            for kind,table in RUNTIME_TABLES.items():
                cursor.execute(
                    f"INSERT INTO hookstride_data.{table} "
                    "VALUES(true,%s::regrole::oid,%s,%s,clock_timestamp()-interval '1 second')",
                    (self.roles[kind],self.target,manifest),
                )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_hold_runtime
                   SELECT true,c.target_id,c.login_oid,c.runtime_manifest_digest,
                          clock_timestamp()-interval '1 second',c.commissioning_until
                   FROM hookstride_data.versioned_billing_role_commission c
                   WHERE c.kind='hold_worker' AND c.login_oid=%s::regrole::oid
                     AND c.target_id=%s AND c.runtime_manifest_digest=%s""",
                (self.roles["hold_worker"],self.target,manifest),
            )
            test.assertEqual(cursor.rowcount,1)
            cursor.execute(
                "SELECT hookstride_data.event_plan_hold_worker_role(%s::regrole::oid)",
                (self.roles["hold_worker"],),
            )
            test.assertEqual(cursor.fetchone(),(True,))
            cursor.execute(
                "INSERT INTO hookstride_data.compatible_delivery_logins VALUES(%s::regrole::oid)",
                (self.roles["replay_worker"],),
            )

    def cleanup(self):
        with connection.cursor() as cursor:
            for login in self.created:
                cursor.execute(f"DROP OWNED BY {login}")
                cursor.execute(f"DROP ROLE {login}")

    def dsn(self,kind):
        cfg=connection.settings_dict
        query=urlencode({"sslmode":"verify-full",
                         "sslrootcert":os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]})
        return (
            f"postgresql://{self.roles[kind]}:{PASSWORD}@{cfg['HOST']}:{cfg['PORT']}/"
            f"{quote(cfg['NAME'],safe='')}?{query}"
        )

    def observe_roles(self):
        for kind in self.roles:
            with connect(self.dsn(kind),autocommit=True) as role:
                result=role.execute(
                    "SELECT target_id FROM hookstride_data.versioned_billing_connection_identity()",
                ).fetchone()
                self.test.assertEqual(result,(self.target,),kind)
                if kind=="router":
                    role.execute(
                        "SELECT hookstride_data.versioned_billing_router_heartbeat(%s,%s)",
                        (self.target,self.manifest),
                    )
                elif kind in RUNTIME_TABLES:
                    role.execute(
                        "SELECT hookstride_data.versioned_billing_role_heartbeat(%s,%s,%s)",
                        (kind,self.target,self.manifest),
                    )
                elif kind=="replay_worker":
                    role.execute("SET hookstride.delivery_epoch='1'")
                    self.test.assertEqual(role.execute(
                        "SELECT hookstride_data.refresh_versioned_replay_worker()",
                    ).fetchone(),(True,))
                elif kind=="polling_runtime":
                    self.test.assertEqual(role.execute(
                        "SELECT hookstride_data.polling_lease_runtime_ready(%s)",(self.target,),
                    ).fetchone(),(True,))
                elif kind=="hold_worker":
                    role.execute(
                        "SELECT hookstride_data.event_plan_hold_heartbeat(%s,%s)",
                        (self.target,self.manifest),
                    )

    def publish_private_verifier(self):
        from apps.destinations.models import VersionedControlVerifier
        from apps.destinations.studio_trust import versioned_control_signer

        _,signer=versioned_control_signer()
        VersionedControlVerifier.objects.update_or_create(
            pk=1,defaults={"public_key":signer.public_key().public_bytes_raw()},
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.publish_versioned_private_control_verifier(%s,%s)",
                (self.target,self.manifest),
            )
            self.test.assertEqual(cursor.fetchone(),(True,))

    def go_test(self,name,env):
        result=subprocess.run(
            [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],"-test.run",f"^{name}$","-test.v"],
            timeout=30,check=False,capture_output=True,text=True,
            env={"PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",**env},
        )
        self.test.assertEqual(result.returncode,0,result.stdout[-3000:])
        self.test.assertIn(f"--- PASS: {name}",result.stdout)
        return result.stdout

    def observe_private_wire(self):
        from apps.events.versioned_control_wire import confirm_wire_receipt, prepare_wire_challenge

        self.publish_private_verifier()
        command,body,key_id,proof=prepare_wire_challenge()
        output=self.go_test("TestVersionedPrivateControlActualHTTPS",{
            "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_BODY":base64.b64encode(body).decode(),
            "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_KEYID":key_id,
            "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_SIGNATURE":proof,
            "HOOKSTRIDE_PRIVATE_CONTROL_BASE_DSN":self.dsn("base"),
            "HOOKSTRIDE_PRIVATE_CONTROL_LISTENER_DSN":self.dsn("private_control_listener"),
            "HOOKSTRIDE_PRIVATE_CONTROL_WRITER_DSN":self.dsn("private_control_writer"),
        })
        rows=[line.split("WIRE_RECEIPT_JSON:",1)[1] for line in output.splitlines()
              if "WIRE_RECEIPT_JSON:" in line]
        self.test.assertEqual(len(rows),1)
        self.test.assertTrue(confirm_wire_receipt(command,key_id,json.loads(rows[0])))

    def observe_hold_notice(self):
        from apps.billing.models import VersionedHoldNoticeHealth
        from apps.billing.versioned_hold_notices import dispatch_versioned_hold_notices

        with (
            override_settings(RESEND_API_KEY="synthetic-no-provider-call",
                              AUTH_EMAIL_FROM="qa@example.invalid"),
            patch("apps.billing.versioned_hold_notices.httpx.post") as send,
        ):
            self.test.assertEqual(dispatch_versioned_hold_notices(),0)
            send.assert_not_called()
        self.test.assertTrue(VersionedHoldNoticeHealth.objects.filter(
            pk=1,target_id=self.target,runtime_manifest_digest=self.manifest,
        ).exists())

    @contextmanager
    def observed_mtls_edge(self):
        from apps.destinations.inbound_mtls_issuer import _b64
        from apps.destinations.inbound_mtls_readiness import (
            EDGE_DOMAIN,
            EDGE_HOST,
            EDGE_PORT,
            EDGE_VERSION,
            _canonical,
            verified_edge_lease,
        )
        from apps.destinations.models import VersionedMTLSRuntimeHealth
        from apps.destinations.versioned_mtls_runtime_health import validate_runtime_receipt

        output=self.go_test("TestVersionedBillingQAMTLSRuntimeWire",{
            "HOOKSTRIDE_BILLING_QA_MTLS_READER_DSN":self.dsn("mtls_listener"),
            "HOOKSTRIDE_BILLING_QA_MTLS_WRITER_DSN":self.dsn("mtls_writer"),
            "HOOKSTRIDE_BILLING_QA_TARGET":str(self.target),
            "HOOKSTRIDE_BILLING_QA_MANIFEST":self.manifest,
        })
        rows=[line.split("MTLS_RUNTIME_RECEIPT_JSON:",1)[1] for line in output.splitlines()
              if "MTLS_RUNTIME_RECEIPT_JSON:" in line]
        self.test.assertEqual(len(rows),1)
        envelope=json.loads(rows[0])
        command=base64.b64decode(envelope["command"],validate=True)
        receipt=base64.b64decode(envelope["receipt"],validate=True)
        proof=base64.b64decode(envelope["proof"],validate=True)
        now=int(timezone.now().timestamp())
        attestor=Ed25519PrivateKey.generate()
        edge=_canonical({
            "version":EDGE_VERSION,"host":EDGE_HOST,"port":EDGE_PORT,
            "instance":json.loads(receipt)["instance"],"checked_at":now,"expires_at":now+90,
            "ordinary_origin_sha256":"a"*64,"direct_origin_denied":True,
        })
        with tempfile.TemporaryDirectory(prefix="hookstride-full-qa-edge-") as directory:
            root=Path(directory)
            (root/"attestor-verifier").write_text(_b64(attestor.public_key().public_bytes_raw()))
            (root/"edge-attestation.json").write_text(json.dumps({
                "payload":_b64(edge),"signature":_b64(attestor.sign(EDGE_DOMAIN+edge)),
            }))
            with patch("apps.destinations.inbound_mtls_readiness.EDGE_DIRECTORY",root):
                actual=verified_edge_lease()
                observed,expires=validate_runtime_receipt(
                    command=command,receipt=receipt,signature=proof,target_id=self.target,
                    manifest=self.manifest,edge=actual,now=now,
                )
                VersionedMTLSRuntimeHealth.objects.update_or_create(pk=1,defaults={
                    "target_id":self.target,"runtime_manifest_digest":self.manifest,
                    "instance":actual["instance"],"command":command,"receipt":receipt,
                    "signature":proof,"observed_at":observed,"expires_at":expires,
                })
                yield
