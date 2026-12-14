"""Explicit pytest plugin for shared Django and Go integration jobs."""

import os
import subprocess
from urllib.parse import urlsplit

import pytest
from django.db import connection


@pytest.fixture(scope="session", autouse=True)
def initialize_shared_go_schema(django_db_setup, django_db_blocker):
    # Do not depend on project sync tests running before the escrow tests.
    with django_db_blocker.unblock(), connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), inet_server_port()")
        name, port = cursor.fetchone()
    assert name == "hookstride_data_plane_test"
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    dsn = os.environ["HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"]
    assert os.environ["HOOKSTRIDE_ESCROW_TEST_DATABASE_URL"] == dsn
    parsed = urlsplit(dsn)
    assert parsed.hostname == "127.0.0.1" and parsed.path == "/" + name
    assert parsed.port == int(connection.settings_dict["PORT"] or port)
    assert parsed.query == "sslmode=disable"
    subprocess.run(
        [os.environ["HOOKSTRIDE_DATA_PLANE_TEST_BINARY"], "init-schema"],
        env={**os.environ, "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn},
        check=True,
        timeout=20,
    )
