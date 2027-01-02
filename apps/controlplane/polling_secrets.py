"""Read only the login mounted for this service. Never use its primary DB."""
from pathlib import Path


def polling_secret(name):
    try:
        return (Path("/run/polling") / name).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""
