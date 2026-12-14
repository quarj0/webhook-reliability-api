"""Regression checks for UTF-8 Core Metadata description validation."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "check_public_package", Path(__file__).resolve().parents[1] / "check_public_package.py"
)
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


def test_metadata_description_preserves_unicode_and_markdown():
    description = "# Hookstride\n\nThe installer’s executable directory.\n"
    raw = b"Metadata-Version: 2.4\nName: hookstride-cli\n\n" + description.encode("utf-8")
    assert package.metadata_description(raw) == description
    assert package.metadata_description(raw.replace(b"\n", b"\r\n")) == description


def test_metadata_description_rejects_invalid_utf8_and_missing_body():
    with pytest.raises(UnicodeDecodeError):
        package.metadata_description(b"Name: hookstride-cli\n\n\xff")
    with pytest.raises(SystemExit, match="description is missing"):
        package.metadata_description(b"Name: hookstride-cli\n")
