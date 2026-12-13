"""Dedicated pytest settings for one disposable loopback PostgreSQL database."""

from config.billing_test_settings import *  # noqa: F403
from config.billing_test_settings import DATABASES

db = DATABASES["default"]
if db["HOST"] != "127.0.0.1" or db["NAME"] != "hookstride_ci":
    raise RuntimeError("Shared PostgreSQL tests require the local hookstride_ci fixture.")
db["TEST"] = {"NAME": "hookstride_data_plane_test"}
