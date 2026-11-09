"""Verify schema generation is strict and describes the real forwarding wire contract."""

import json
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase
from jsonschema import Draft4Validator


class LocalForwardingSchemaTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        output, errors = StringIO(), StringIO()
        call_command(
            "spectacular",
            format="openapi-json",
            validate=True,
            fail_on_warn=True,
            stdout=output,
            stderr=errors,
        )
        cls.schema = json.loads(output.getvalue())
        cls.diagnostics = errors.getvalue()
        cls.base = "/control/v1/projects/{project_id}/local-sessions/"

    def operation(self, suffix="", method="post"):
        return self.schema["paths"][self.base + suffix][method]

    def response_schema(self, suffix="", status="200", method="post"):
        return self.operation(suffix, method)["responses"][status]["content"]["application/json"][
            "schema"
        ]

    def validate_payload(self, schema, payload):
        Draft4Validator({"components": self.schema["components"], **schema}).validate(payload)

    def test_generation_has_no_errors_or_warnings_and_all_operations_are_authenticated(self):
        self.assertEqual(self.diagnostics, "")
        for suffix, method in [
            ("", "get"),
            ("", "post"),
            ("{session_id}/poll/", "post"),
            ("{session_id}/revoke/", "post"),
            ("{session_id}/events/{message_id}/ack/", "post"),
        ]:
            with self.subTest(suffix=suffix, method=method):
                operation = self.operation(suffix, method)
                self.assertEqual(operation["security"], [{"ControlPlaneToken": []}])
                for parameter in operation["parameters"]:
                    self.assertEqual(parameter["schema"], {"type": "string", "format": "uuid"})

    def test_create_and_poll_requests_have_the_actual_validation_bounds(self):
        components = self.schema["components"]["schemas"]
        create = self.operation()["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        create = components[create.rsplit("/", 1)[1]]
        self.assertEqual(create["required"], ["source_id"])
        self.assertEqual(create["properties"]["source_id"]["format"], "uuid")
        self.assertEqual(
            create["properties"]["ttl_seconds"],
            {
                "type": "integer",
                "minimum": 60,
                "maximum": 3600,
                "default": 3600,
            },
        )
        poll = self.operation("{session_id}/poll/")["requestBody"]["content"]["application/json"][
            "schema"
        ]["$ref"]
        poll = components[poll.rsplit("/", 1)[1]]
        self.assertEqual(
            poll["properties"]["wait_seconds"],
            {
                "type": "integer",
                "minimum": 0,
                "maximum": 15,
                "default": 15,
            },
        )
        for suffix in ["{session_id}/revoke/", "{session_id}/events/{message_id}/ack/"]:
            self.assertNotIn("requestBody", self.operation(suffix))

    def test_success_response_shapes_match_handler_payloads(self):
        session = {
            "id": "00000000-0000-0000-0000-000000000001",
            "source_id": "00000000-0000-0000-0000-000000000002",
            "expires_at": "2026-11-09T00:00:00Z",
        }
        self.validate_payload(
            self.response_schema(status="201"), {**session, "max_payload_bytes": 65536}
        )
        self.validate_payload(self.response_schema(method="get"), {"sessions": [session]})
        self.validate_payload(self.response_schema("{session_id}/poll/"), {"events": []})
        self.validate_payload(
            self.response_schema("{session_id}/poll/"),
            {
                "events": [
                    {
                        "event": {
                            "id": session["id"],
                            "source_id": session["source_id"],
                            "type": "test.created",
                            "received_at": session["expires_at"],
                            "data": {"nested": [1, None, {"ok": True}]},
                        },
                        "attempt": 2,
                    }
                ]
            },
        )
        self.validate_payload(
            self.response_schema("{session_id}/events/{message_id}/ack/"), {"acknowledged": True}
        )
        self.validate_payload(self.response_schema("{session_id}/revoke/"), {"revoked": True})

    def test_failure_schemas_describe_validation_access_and_session_state(self):
        for payload in [
            {"source_id": ["This field is required."]},
            {"ttl_seconds": ["Ensure this value is less than or equal to 3600."]},
            {"detail": "JSON parse error"},
        ]:
            self.validate_payload(self.response_schema(status="400"), payload)
        self.validate_payload(
            self.response_schema("{session_id}/poll/", "400"),
            {"wait_seconds": ["A valid integer is required."]},
        )
        for status in ["401", "403", "404", "429"]:
            self.validate_payload(self.response_schema(status=status), {"detail": "Denied"})
        self.validate_payload(self.response_schema(status="409"), {"detail": "Capacity reached"})
        for reason in ["expired", "revoked", "queue_full", "payload_too_large", "delivery_limit"]:
            self.validate_payload(
                self.response_schema("{session_id}/poll/", "410"),
                {"detail": "Local session stopped.", "reason": reason},
            )
