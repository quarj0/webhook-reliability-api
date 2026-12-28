"""The dedicated TLS service is opt-in and never shares the ordinary hostname."""

from pathlib import Path

import yaml


def test_mtls_staging_overlay_is_default_off_and_exact_tcp_passthrough():
    root = Path(__file__).resolve().parents[1]
    overlay = yaml.safe_load((root / "docker-compose.go-staging.mtls.yml").read_text())
    services = overlay["services"]
    assert "HOOKSTRIDE_GO_STAGING_MTLS" not in services["config-sync"]["environment"]
    for key in ("HOOKSTRIDE_GO_STAGING_MTLS_PUBLISHER_LOGIN",
                "HOOKSTRIDE_GO_STAGING_MTLS_LISTENER_LOGIN",
                "HOOKSTRIDE_GO_STAGING_MTLS_INGRESS_WRITER_LOGIN"):
        assert services["config-sync"]["environment"][key].endswith(":-}")
    service = services["go-inbound-mtls"]
    assert service["profiles"] == ["mtls-staging"]
    assert service["command"] == ["serve-mtls-ingress"] and service["read_only"]
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert "ports" not in service
    assert set(service["networks"]) == {"control-db", "api-access", "mtls-readiness-private"}
    assert service["networks"]["mtls-readiness-private"]["aliases"] == ["hookstride-mtls-readiness"]
    assert overlay["networks"]["mtls-readiness-private"] == {
        "external": True, "name": "hookstride-mtls-readiness-staging",
    }
    environment = service["environment"]
    assert environment["HOOKSTRIDE_GO_MTLS_HOSTNAME"] == "mtls-dev.hookstride.com"
    assert environment["HOOKSTRIDE_GO_MTLS_PUBLIC_PORT"] == "8443"
    assert (
        environment["HOOKSTRIDE_DATA_PLANE_DATABASE_URL"]
        != environment["HOOKSTRIDE_GO_MTLS_AUTH_DATABASE_URL"]
    )
    assert environment["HOOKSTRIDE_GO_MTLS_LISTEN_ADDR"] == "0.0.0.0:8443"
    labels = service["labels"]
    assert (
        labels["traefik.tcp.routers.hookstride-mtls-dev.rule"]
        == "HostSNI(`mtls-dev.hookstride.com`)"
    )
    assert labels["traefik.tcp.routers.hookstride-mtls-dev.tls.passthrough"] == "true"
    assert labels["traefik.tcp.routers.hookstride-mtls-dev.entrypoints"] == "mtls-dev-tcp"
    assert labels["traefik.tcp.services.hookstride-mtls-dev.loadbalancer.server.port"] == "8443"
    assert not any("traefik.http." in key or "8095" in str(labels[key]) for key in labels)
    assert all(
        volume["read_only"] and not volume["bind"]["create_host_path"]
        and volume["source"].startswith("/var/lib/hookstride/mtls-dev/")
        for volume in service["volumes"]
    )
    issuer = yaml.safe_load((root / "docker-compose.go-staging.mtls-issuer.yml").read_text())
    replay = next(v for v in issuer["services"]["mtls-issuer"]["volumes"]
                  if v["target"] == "/run/mtls-issuer/replay")
    assert replay["source"] == "/var/lib/hookstride/mtls-dev/issuer/replay"
    assert not replay.get("read_only", False) and not replay["bind"]["create_host_path"]
    for base in ("docker-compose.go-staging.yml", "docker-compose.go-staging.registry.yml"):
        default = yaml.safe_load((root / base).read_text())["services"]
        assert "go-inbound-mtls" not in default
        assert not any(key.startswith("HOOKSTRIDE_GO_STAGING_MTLS")
                       for key in default["config-sync"]["environment"])
