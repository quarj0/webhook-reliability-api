import unittest
from unittest.mock import patch

from production_deploy_shadow import RuntimeShadowHost, ShadowHost, _probe
from production_route_transaction import encode_runtime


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


    def test_go_probe_requires_exact_runtime_header(self):
        baseline = b"HTTP/2 200\r\nX-Hookstride-API-Release: aaaaaaa\r\n"
        for extra in (
            b"",
            b"X-Hookstride-Data-Plane: django\r\n",
            b"X-Hookstride-Data-Plane: go\r\nX-Hookstride-Data-Plane: go\r\n",
        ):
            with patch("production_deploy_shadow._run", return_value=baseline + extra):
                self.assertFalse(_probe(False, "/api/v2/health/", 200, "aaaaaaa",
                                        data_plane="go"))
        with patch("production_deploy_shadow._run", return_value=(
            baseline + b"X-Hookstride-Data-Plane: go\r\n"
        )):
            self.assertTrue(_probe(False, "/api/v2/health/", 200, "aaaaaaa", data_plane="go"))

    def test_sanitized_probe_requires_header_absence_and_exact_release(self):
        baseline = b"HTTP/2 200\r\nX-Hookstride-API-Release: aaaaaaa\r\n"
        with patch("production_deploy_shadow._run", return_value=baseline):
            self.assertTrue(
                _probe(False, "/api/v2/health/", 200, "aaaaaaa", absent_data_plane=True)
            )
        for extra in (b"X-Hookstride-Data-Plane: go\r\n", b"X-Hookstride-Data-Plane: \r\n"):
            with patch("production_deploy_shadow._run", return_value=baseline + extra):
                self.assertFalse(
                    _probe(False, "/api/v2/health/", 200, "aaaaaaa", absent_data_plane=True)
                )

    def test_runtime_checks_both_control_and_data_planes_at_origin_and_edge(self):
        slot = "hookstride-prod-private-candidate-aaaaaaa"
        with (
            patch("production_deploy_shadow._probe", return_value=True) as probe,
            patch("production_deploy_shadow._run") as run,
            patch("production_deploy_shadow._read_route",
                  return_value=(encode_runtime(slot), None)),
        ):
            self.assertTrue(RuntimeShadowHost().public_healthy(
                "hookstride-prod-private-candidate-aaaaaaa",
            ))
        for command in ("check-worker-network", "check-health"):
            run.assert_any_call(["/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
                                 "exec", "hookstride-prod-managed-go-api-aaaaaaa",
                                 "/hookstride-data-plane", command], 10)
        self.assertEqual(probe.call_count, 8)
        for origin in (True, False):
            probe.assert_any_call(origin, "/control/v2/me/", 401, "aaaaaaa")
            probe.assert_any_call(origin, "/api/v2/health/", 200, "aaaaaaa", data_plane="go")
            probe.assert_any_call(origin, "/api/v2/events/", 401, "aaaaaaa", data_plane="go")


    def test_sanitized_runtime_keeps_private_checks_and_requires_absence_at_both_edges(self):
        slot = "hookstride-prod-private-candidate-aaaaaaa"
        with (
            patch("production_deploy_shadow._probe", return_value=True) as probe,
            patch("production_deploy_shadow._run") as run,
            patch("production_deploy_shadow._read_route", return_value=(
                encode_runtime(slot, hide_data_plane=True), None,
            )),
        ):
            self.assertTrue(RuntimeShadowHost().public_healthy(slot))
        self.assertEqual(run.call_count, 2)
        for origin in (True, False):
            probe.assert_any_call(origin, "/api/v2/health/", 200, "aaaaaaa", absent_data_plane=True)
            probe.assert_any_call(origin, "/api/v2/events/", 401, "aaaaaaa", absent_data_plane=True)

    def test_runtime_never_accepts_public_liveness_without_private_readiness(self):
        with (
            patch("production_deploy_shadow._run", side_effect=RuntimeError("DB unavailable")),
            patch("production_deploy_shadow._probe", return_value=True) as probe,
            self.assertRaises(RuntimeError),
        ):
            RuntimeShadowHost().public_healthy("hookstride-prod-private-candidate-aaaaaaa")
        probe.assert_not_called()
