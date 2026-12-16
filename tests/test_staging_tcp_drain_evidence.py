import itertools
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import staging_tcp_drain_evidence as drain
from scripts.staging_api_release import ReleaseError

HEADER = "sl local_address rem_address st tx_queue rx_queue tr tm->when retrnsmt uid"


def row(state, *, port="1F40", width=8):
    return f"0: {'0' * width}:{port} {'0' * width}:0000 {state} 0 0 0 0 0 0"


def test_counts_active_connecting_and_closing_states_only_on_api_port():
    states = ("01", "02", "03", "04", "05", "07", "08", "09", "0B", "0C", "0D")
    observed = [row(state) for state in states] + [row("06"), row("0A"), row("01", port="0050")]
    assert drain.parse_tcp("\n".join([HEADER, *observed]), 8) == (len(states), 1)
    v6 = HEADER.replace("rem_address", "remote_address")
    assert drain.parse_tcp("\n".join([v6, row("01", width=32)]), 32) == (1, 0)


@pytest.mark.parametrize("content", ["", "wrong header", HEADER + "\nshort",
                                     HEADER + "\n" + row("FF"),
                                     HEADER + "\n" + row("01", width=7)])
def test_malformed_tables_are_rejected(content):
    with pytest.raises(ReleaseError):
        drain.parse_tcp(content, 8)


def test_namespace_cannot_be_host_or_change_and_both_tables_are_required(monkeypatch):
    fd = 3
    close = Mock()
    monkeypatch.setattr(drain.os, "open", Mock(return_value=fd))
    monkeypatch.setattr(drain.os, "close", close)
    ns = SimpleNamespace(st_dev=1, st_ino=2)
    host = SimpleNamespace(st_dev=1, st_ino=1)
    namespace = Mock(side_effect=itertools.cycle([ns, host, ns]))
    monkeypatch.setattr(drain.os, "stat", namespace)
    tables = Mock(side_effect=[HEADER + "\n" + row("0A"), FileNotFoundError()])
    monkeypatch.setattr(drain, "read_at", tables)
    with pytest.raises(FileNotFoundError):
        drain.count_connections(42)
    close.assert_called_once_with(fd)
    namespace.side_effect = [ns, ns]
    with pytest.raises(ReleaseError, match="shared with the host"):
        drain.count_connections(42)
    namespace.side_effect = [ns, host]
    with pytest.raises(ReleaseError, match="namespace changed"):
        drain.count_connections(42, (1, 3))


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    peer_tls = {"certResolver": "letsencrypt"}
    route_path, journal = tmp_path / "route.yaml", tmp_path / "pending.json"
    route_path.write_text(drain.route.route_config("blue", peer_tls))
    monkeypatch.setattr(drain.route, "ROUTE", route_path)
    monkeypatch.setattr(drain.route, "JOURNAL", journal)
    monkeypatch.setattr(drain.slots, "STATE", tmp_path)
    topo = Mock(return_value=peer_tls)
    monkeypatch.setattr(drain.route, "topology", topo)
    wait = Mock()
    monkeypatch.setattr(drain.route, "wait", wait)
    identity = Mock(side_effect=lambda slot: (slot, {"blue": 12, "green": 13}[slot], "start"))
    monkeypatch.setattr(drain, "identity", identity)
    sockets = Mock(return_value=(0, (1, 2)))
    monkeypatch.setattr(drain, "count_connections", sockets)
    ticks = itertools.count(step=2)
    monkeypatch.setattr(drain.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(drain.time, "sleep", Mock())
    monkeypatch.setattr(drain, "MIN_ZERO_SECONDS", 4)
    return SimpleNamespace(route=route_path, journal=journal, topo=topo, wait=wait,
                           identity=identity, sockets=sockets, state=tmp_path)


def test_only_inactive_slot_is_observed_and_route_is_untouched(fixture, capsys):
    original = fixture.route.read_bytes()
    drain.observe("green", "token")
    assert [call.args[0] for call in fixture.sockets.call_args_list] == [13, 13, 13, 13]
    assert all(call.args == ("blue", "token") for call in fixture.wait.call_args_list)
    assert fixture.route.read_bytes() == original
    assert capsys.readouterr().out == "samples=4 tcp_live=0 zero_window_seconds=4\n"


@pytest.mark.parametrize("fault", ["active", "public-journal", "private-journal", "unknown",
                                   "drift", "topology", "process", "nonzero", "missing-proc"])
def test_fails_closed_without_route_changes(fixture, fault, capsys):
    slot = "green"
    if fault == "active":
        slot = "blue"
    elif fault == "public-journal":
        fixture.journal.write_text("{}")
    elif fault == "private-journal":
        (fixture.state / "proxy").mkdir()
        (fixture.state / "proxy/cutover.pending.json").write_text("{}")
    elif fault == "unknown":
        fixture.route.write_text("unknown")
    elif fault == "drift":
        fixture.wait.side_effect = lambda *_args, **_kw: fixture.route.write_text("external drift")
    elif fault == "topology":
        fixture.topo.side_effect = [{}, {"certResolver": "different"}]
        fixture.route.write_text(drain.route.route_config("blue", {}))
    elif fault == "process":
        fixture.identity.side_effect = [("green", 13, "start"), ("blue", 12, "start"),
                                        ("green", 14, "start")]
    elif fault == "nonzero":
        fixture.sockets.return_value = (1, (1, 2))
    elif fault == "missing-proc":
        fixture.sockets.side_effect = FileNotFoundError()
    expected = fixture.route.read_bytes()
    with pytest.raises((ReleaseError, FileNotFoundError)):
        drain.observe(slot, "token")
    assert fixture.route.read_bytes() == (b"external drift" if fault == "drift" else expected)
    if fault != "nonzero":
        assert capsys.readouterr().out == ""
    else:
        assert capsys.readouterr().out == "samples=1 tcp_live=1\n"


def test_rejects_ambiguous_docker_identity(monkeypatch):
    listed = Mock(return_value=b"unexpected\n" + b"a" * 64)
    monkeypatch.setattr(drain.slots, "docker", listed)
    with pytest.raises(ReleaseError, match="identity is ambiguous"):
        drain.identity("green")


def test_docker_identity_rejects_public_labels_and_host_network(monkeypatch):
    image_id = "a" * 64
    name = drain.slots.slot_name("green")
    data = {
        "Id": image_id, "Name": "/" + name,
        "Config": {"Cmd": drain.slots.COMMAND, "Labels": {
            drain.slots.MARKER: "green", "traefik.enable": "false",
        }},
        "State": {"Running": True, "Pid": 13, "StartedAt": "start"},
        "HostConfig": {
            "NetworkMode": drain.slots.PROJECT,
            "PortBindings": {"8000/tcp": [
                {"HostIp": "127.0.0.1", "HostPort": str(drain.slots.slot_port("green"))},
            ]},
        },
        "NetworkSettings": {"Networks": {drain.slots.PROJECT: {}}},
    }
    monkeypatch.setattr(drain.slots, "docker", Mock(return_value=image_id.encode()))
    monkeypatch.setattr(drain.slots, "inspect", Mock(return_value=data))
    assert drain.identity("green") == (image_id, 13, "start")
    data["Config"]["Labels"]["traefik.tcp.routers.example.rule"] = "test"
    with pytest.raises(ReleaseError, match="identity or routing labels"):
        drain.identity("green")
    del data["Config"]["Labels"]["traefik.tcp.routers.example.rule"]
    data["HostConfig"]["NetworkMode"] = "host"
    with pytest.raises(ReleaseError, match="exposure or network"):
        drain.identity("green")
