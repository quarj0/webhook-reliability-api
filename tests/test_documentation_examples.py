"""Public receiver examples must remain valid Python with secure defaults."""

import ast
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_public_python_examples_compile():
    examples = sorted(EXAMPLES.rglob("*.py"))
    assert examples, "No Python examples found"
    for path in examples:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_receiver_examples_require_signature_and_idempotent_processing():
    for file in (EXAMPLES / "django/views.py", EXAMPLES / "fastapi/receiver.py"):
        source = file.read_text(encoding="utf-8")
        assert "hmac.compare_digest" in source, file
        assert "X-Webhook" in source or "x-webhook" in source, file
        assert "time.time()" in source, file
        assert "NotImplementedError" in source, file
        assert "event_id" in source, file


def test_no_project_specific_business_claims_in_generic_receiver():
    source = (EXAMPLES / "django/views.py").read_text(encoding="utf-8")
    assert "VoteEasy" not in source
    assert "Marketlift" not in source
    assert "Idovra" not in source
