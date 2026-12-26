"""Exact proxy repair tests; mocked unit cases plus hosted actual Docker fixture."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import production_proxy_attachment as attachment


def fixture():
    pin = {"schema_version": 1, "proxy_name": attachment.PROXY_NAME,
           "network_name": attachment.PRIVATE_NAME, "network_id": "a" * 64,
           "proxy_image_id": "sha256:" + "b" * 64}
    network = {"Name": pin["network_name"], "Id": pin["network_id"],
               "Driver": "bridge", "Internal": True, "EnableIPv6": False}
    proxy = {"Name": "/" + pin["proxy_name"], "Id": "c" * 64,
             "Image": pin["proxy_image_id"], "State": {"Running": True},
             "NetworkSettings": {"Networks": {"coolify": {"NetworkID": "d" * 64}}}}
    return pin, network, proxy


class ProxyAttachmentTests(TestCase):
    def test_exact_recreated_proxy_repair_and_read_only_shadow(self):
        pin, network, proxy = fixture()
        attached = copy.deepcopy(proxy)
        attached["NetworkSettings"]["Networks"][pin["network_name"]] = {
            "NetworkID": pin["network_id"], "IPAddress": "172.20.0.3",
            "IPAMConfig": None, "Links": None,
        }
        connection = mock.Mock()
        kwargs = {"inspect_proxy": mock.Mock(return_value=proxy),
                  "inspect_network": mock.Mock(return_value=network),
                  "connect": connection, "forbidden": {"worker-db", "worker-egress"}}
        with self.assertRaises(ValueError):
            attachment.ensure(pin, network, **kwargs, apply=False)
        connection.assert_not_called()
        kwargs["inspect_proxy"] = mock.Mock(side_effect=[proxy, proxy, attached])
        self.assertTrue(attachment.ensure(pin, network, **kwargs, apply=True))
        connection.assert_called_once_with(network["Id"], proxy["Id"])
        kwargs["inspect_proxy"] = mock.Mock(return_value=attached)
        connection.reset_mock()
        self.assertFalse(attachment.ensure(pin, network, **kwargs, apply=False))
        connection.assert_not_called()

    def test_wrong_image_bridge_or_worker_network_never_connects(self):
        pin, network, proxy = fixture()
        connection = mock.Mock()
        other = copy.deepcopy(proxy)
        other["NetworkSettings"]["Networks"]["worker-db"] = {"NetworkID": "e" * 64}
        for candidate, bridge in (
            ({**proxy, "Image": "sha256:" + "f" * 64}, network),
            (proxy, {**network, "Id": "e" * 64}),
            (proxy, {**network, "Internal": False}),
            (other, network),
        ):
            with self.assertRaises(ValueError):
                attachment.ensure(pin, bridge, inspect_proxy=lambda candidate=candidate: candidate,
                                  inspect_network=lambda bridge=bridge: bridge, connect=connection,
                                  forbidden={"worker-db"}, apply=True)
        connection.assert_not_called()

    def test_root_pin_file_no_symlink_or_unprotected_file(self):
        import json

        pin, _, _ = fixture()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "pin"
            path.write_text(json.dumps(pin))
            path.chmod(0o600)
            self.assertEqual(attachment.read_pin(path), pin)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                attachment.read_pin(path)
            path.chmod(0o600)
            link = Path(directory) / "link"
            link.symlink_to(path)
            with self.assertRaises(OSError):
                attachment.read_pin(link)
