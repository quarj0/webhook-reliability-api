import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

from scripts import staging_private_rehearsal as private

TOKEN = "whrctl_" + "a" * 48


def inspect_fixture(database, ident="source"):
    return {
        "Id": ident,
        "Config": {"Env": [
            "DJANGO_ALLOWED_HOSTS=api-dev.hookstride.com",
            f"DATABASE_URL=postgresql://fixture:fixture@host.example/{database}",
        ]},
    }


class StagingPrivateRehearsalTests(TestCase):
    @patch.dict(os.environ, {}, clear=True)
    @patch.object(private, "run_django")
    def test_fixture_credential_is_cleaned_after_operator_failure(self, django):
        django.side_effect = [private.RESULT + TOKEN + "\n", ""]
        with (
            self.assertRaisesRegex(RuntimeError, "test failure"),
            private.private_credential("staging-source") as address,
        ):
            self.assertTrue(address.endswith("@example.invalid"))
            self.assertEqual(os.environ[private.TOKEN_ENV], TOKEN)
            raise RuntimeError("test failure")
        self.assertNotIn(private.TOKEN_ENV, os.environ)
        create, clean = [c.args for c in django.call_args_list]
        self.assertEqual(create[2:], clean[2:])
        self.assertNotIn(TOKEN, str(django.call_args_list))
        self.assertEqual(clean[1], private.CLEAN)

    @patch.dict(os.environ, {}, clear=True)
    @patch.object(private, "run_django")
    def test_bad_mint_output_does_not_run_the_rehearsal(self, django):
        django.side_effect = [private.RESULT + "not-a-credential", ""]
        with (
            self.assertRaises(private.slots.ReleaseError),
            private.private_credential("staging-source"),
        ):
            self.fail("No authenticated rehearsal is allowed")
        self.assertNotIn(private.TOKEN_ENV, os.environ)
        self.assertEqual(django.call_count, 2)

    @patch.object(private.slots, "check_slot")
    @patch.object(private.slots, "inspect", return_value=inspect_fixture("same"))
    @patch.object(private.slots, "docker", return_value=b"prod")
    @patch.object(private.slots, "live_source", return_value=inspect_fixture("same"))
    def test_shared_database_name_is_rejected(self, _live, _docker, _inspect, check):
        with self.assertRaisesRegex(private.slots.ReleaseError, "share a database name"):
            private.staged_source()
        check.assert_not_called()

    @patch.object(private.slots, "check_slot")
    @patch.object(private.slots, "docker", return_value=b"prod")
    @patch.object(private.slots, "live_source", return_value=inspect_fixture("staging"))
    def test_slot_database_mismatch_is_rejected(self, _live, _docker, _check):
        with (
            patch.object(
                private.slots,
                "inspect",
                side_effect=[inspect_fixture("production"), inspect_fixture("foreign")],
            ),
            self.assertRaisesRegex(private.slots.ReleaseError, "same staging database"),
        ):
            private.staged_source()

    @patch.dict(os.environ, {private.TOKEN_ENV: TOKEN}, clear=True)
    @patch.object(private.http.client, "HTTPConnection")
    def test_guard_requires_the_same_private_identity_and_no_memberships(self, connect):
        response = connect.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = (
            b'{"user":{"email":"probe@example.invalid"},"memberships":[],"support_staff":false}'
        )
        private.confirm_profile(18081, "probe@example.invalid")
        response.read.return_value = (
            b'{"user":{"email":"probe@example.invalid"},"memberships":[{}],"support_staff":false}'
        )
        with self.assertRaises(private.slots.ReleaseError):
            private.confirm_profile(18081, "probe@example.invalid")

    @patch.dict(os.environ, {}, clear=True)
    def test_rehearsal_uses_only_existing_private_controllers(self):
        @contextmanager
        def credential(source):
            self.assertEqual(source, "staging-source")
            yield "probe@example.invalid"

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control = Mock()
            profile = Mock()
            with (
                patch.object(private.slots, "STATE", root),
                patch.object(private, "safe_state", return_value=root / "bin/nginx"),
                patch.object(private, "staged_source", return_value="staging-source"),
                patch.object(private.slots, "command"),
                patch.object(private.slots, "control", control),
                patch.object(private, "confirm_profile", profile),
                patch.object(private, "private_credential", credential),
            ):
                private.run(SimpleNamespace(
                    deployments_fenced=True, infra_checkout="checked",
                    recover=False, preflight=False,
                ))
            self.assertEqual(control.call_args_list, [
                call("init", "blue", "checked"), call("switch", "green", "checked"),
                call("switch", "blue", "checked"),
            ])
            self.assertEqual(profile.call_args_list, [
                call(18081, "probe@example.invalid"), call(18082, "probe@example.invalid"),
                call(18080, "probe@example.invalid"),
            ])
