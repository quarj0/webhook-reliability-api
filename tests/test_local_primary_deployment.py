from pathlib import Path

from scripts.ops.database_latency import summarize

ROOT = Path(__file__).resolve().parents[1]


def test_private_primary_has_no_public_port_and_keeps_durability():
    compose = (ROOT / "deploy/database/local-primary.compose.yml").read_text()
    assert "ports:" not in compose
    assert "external: true" in compose
    assert "ssl=on" in compose
    assert "fsync=on" in compose
    assert "synchronous_commit=on" in compose
    assert "full_page_writes=on" in compose
    assert "hookstride-production-postgres-data" in compose


def test_cutover_keeps_worker_isolated():
    active = (ROOT / "docker-compose.coolify.yml").read_text()
    candidate = (ROOT / "docker-compose.coolify.local-db.yml").read_text()
    worker = candidate.split("  worker:\n", 1)[1].split("  database-gateway:\n", 1)[0]
    assert "private_database" not in worker
    assert "ipv4_address: 10.240.242.2" in worker
    assert 'POSTGRES_CONNECT_HOSTADDR: "10.240.242.4"' in worker
    assert "hookstride-production-db" not in active
    assert "hookstride-production-db" in candidate
    assert "redis_data:" in candidate


def test_latency_percentiles():
    assert summarize([4, 2, 3, 1]) == {"p50_ms": 2, "p95_ms": 4, "p99_ms": 4}
