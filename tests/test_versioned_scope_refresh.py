"""Versioned scope publisher preflight rejects implicit or ambiguous TLS settings."""
from urllib.parse import urlencode

import pytest

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_versioned_scope_refresh import _strict_url


def test_strict_publisher_url(tmp_path, monkeypatch):
    ca=tmp_path/"fixture-ca.pem"
    ca.write_bytes(b"synthetic bounded CA bytes")
    for key in ("PGSERVICE","PGSERVICEFILE","PGHOSTADDR","PGOPTIONS","PGSSLKEY",
                "PGSSLCERT","PGSSLROOTCERT","PGSSLMODE","PGCHANNELBINDING"):
        monkeypatch.delenv(key,raising=False)
    query=urlencode({"sslmode":"verify-full","sslrootcert":str(ca)})
    dsn=f"postgresql://fixture:password@localhost:5432/fixture?{query}"
    result=_strict_url(dsn)
    assert result[:4]==("localhost",5432,"fixture","fixture")
    for invalid in (
        dsn.replace("verify-full","require"),
        dsn.replace("localhost","localhost,other"),
        dsn.replace(":5432",""),
        dsn+"&sslmode=verify-full",
        dsn+"&options=-c%20role%3Downer",
        dsn.replace("fixture:password","fixture"),
    ):
        with pytest.raises(GoEscrowConflict,match="TLS identity unavailable"):
            _strict_url(invalid)
    monkeypatch.setenv("PGSERVICE","ambient")
    with pytest.raises(GoEscrowConflict,match="TLS identity unavailable"):
        _strict_url(dsn)
