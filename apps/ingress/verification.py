"""Validate control-plane route definitions before Go publication."""

import re


def valid_event_pattern(pattern: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._:\-]+\*?|\*", pattern))


def valid_match_path(path: str) -> bool:
    return bool(
        re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*", path)
    )
