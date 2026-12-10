import unittest
from unittest.mock import patch

from production_deploy_shadow import ShadowHost, _probe


class ShadowTests(unittest.TestCase):
    def test_public_probe_rejects_cached_wrong_revision_and_duplicates(self):
        for response in (
            b"HTTP/2 200\r\nX-Hookstride-API-Release: bbbbbbb\r\n",
            b"HTTP/2 200\r\nX-Hookstride-API-Release: aaaaaaa\r\n"
            b"X-Hookstride-API-Release: aaaaaaa\r\n",
            b"HTTP/2 503\r\nX-Hookstride-API-Release: aaaaaaa\r\n",
        ):
            with patch("production_deploy_shadow._run", return_value=response):
                self.assertFalse(_probe(False, "/ready/", 200, "aaaaaaa"))

    def test_origin_probe_requires_revision_and_local_tls(self):
        result = b"HTTP/2 401\r\nX-Hookstride-API-Release: aaaaaaa\r\n"
        with patch("production_deploy_shadow._run", return_value=result) as command:
            self.assertTrue(_probe(True, "/api/v1/events/", 401, "aaaaaaa"))
        command = command.call_args.args[0]
        self.assertIn("api.hookstride.com:443:127.0.0.1", command)
        self.assertNotIn("--insecure", command)
        self.assertIn("Cache-Control: no-cache", command)

    def test_shadow_never_recovers_or_applies(self):
        with self.assertRaises(RuntimeError):
            ShadowHost().reconcile(apply=True)
        with (
            patch("production_deploy_shadow.os.path.lexists", return_value=True),
            self.assertRaises(RuntimeError),
        ):
            ShadowHost().reconcile(apply=False)
