from pathlib import Path

from scripts.ops.database_latency import summarize

ROOT = Path(__file__).resolve().parents[1]


def test_cutover_keeps_worker_isolated():
    active = (ROOT / "docker-compose.coolify.yml").read_text()
    candidate = (ROOT / "docker-compose.coolify.local-db.yml").read_text()
    worker = candidate.split("  worker:\n", 1)[1].split("  database-gateway:\n", 1)[0]
    assert "coolify_database" not in worker
    assert "ipv4_address: 10.240.242.2" in worker
    assert 'POSTGRES_CONNECT_HOSTADDR: "10.240.242.4"' in worker
    assert "coolify_database" not in active
    assert "coolify_database: {}" in candidate
    assert "name: coolify" in candidate
    assert "redis_data:" in candidate
    assert candidate.count("/data/coolify/ssl/coolify-ca.crt:/run/hookstride-db/ca.crt:ro") == 6


def test_backup_candidate_uses_existing_coolify_network_and_public_ca():
    candidate = (
        ROOT / "deploy/database/coolify-backup.local-primary.compose.yml"
    ).read_text()
    assert "name: coolify" in candidate
    assert "/data/coolify/ssl/coolify-ca.crt:/run/hookstride-db/ca.crt:ro" in candidate
    assert "ports:" not in candidate


def test_latency_percentiles():
    assert summarize([4, 2, 3, 1]) == {"p50_ms": 2, "p95_ms": 4, "p99_ms": 4}
