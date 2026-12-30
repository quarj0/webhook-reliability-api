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


def test_public_receiver_snippets_do_not_ack_before_durable_storage():
    """Framework snippets must fail closed until the integration is completed."""
    from html.parser import HTMLParser

    class SnippetParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.target = None
            self.parts = []
            self.snippets = {}

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "code" and attrs.get("id") in {
                "guide-receive-fastapi",
                "guide-receive-express",
                "guide-receive-laravel",
            }:
                self.target = attrs["id"]
                self.parts = []

        def handle_data(self, data):
            if self.target:
                self.parts.append(data)

        def handle_endtag(self, tag):
            if tag == "code" and self.target:
                self.snippets[self.target] = "".join(self.parts)
                self.target = None

    docs = EXAMPLES.parent / "apps/webhooks/templates/docs/index.html"
    parser = SnippetParser()
    parser.feed(docs.read_text(encoding="utf-8"))
    assert set(parser.snippets) == {
        "guide-receive-fastapi", "guide-receive-express", "guide-receive-laravel",
    }

    fastapi = parser.snippets["guide-receive-fastapi"]
    ast.parse(fastapi)
    assert "raise HTTPException(status_code=503" in fastapi
    assert 'return {"received": True}' not in fastapi

    express = parser.snippets["guide-receive-express"]
    assert "res.status(503)" in express
    assert "res.status(200)" not in express

    laravel = parser.snippets["guide-receive-laravel"]
    assert "abort(503)" in laravel
    assert "response()->json(['received' => true])" not in laravel

    # The Next.js frontend copies these examples from the canonical HTML.
    frontend = (
        EXAMPLES.parent / "frontend/src/data/django-docs-examples.ts"
    ).read_text(encoding="utf-8")
    assert 'raise HTTPException(status_code=503' in frontend
    assert 'res.status(503)' in frontend
    assert 'abort(503)' in frontend


def test_paystack_public_guidance_explains_dedicated_and_legacy_signatures():
    docs = [
        EXAMPLES.parent / "docs/universal-ingress.md",
        EXAMPLES.parent / "frontend/src/app/docs/page.tsx",
        EXAMPLES.parent / "frontend/src/app/integrations/[slug]/page.tsx",
        EXAMPLES.parent / "frontend/src/components/incoming-manager.tsx",
        EXAMPLES.parent / "apps/webhooks/templates/docs/index.html",
        EXAMPLES.parent / "apps/support/customer_knowledge.md",
    ]
    for path in docs:
        text = path.read_text(encoding="utf-8").lower()
        assert "whsec_" in text, path
        assert "legacy" in text, path
        assert "paystack" in text, path


def test_standalone_receiver_examples_bind_metadata_to_signed_event():
    """The ID/type headers are untrusted until checked against the signed body."""
    django = (EXAMPLES / "django/views.py").read_text(encoding="utf-8")
    fastapi = (EXAMPLES / "fastapi/receiver.py").read_text(encoding="utf-8")
    nextjs = (
        EXAMPLES / "nextjs/app/api/webhooks/route.ts"
    ).read_text(encoding="utf-8")

    header_checks = (
        (
            django,
            'request.headers.get("X-Webhook-Id", "")',
            'request.headers.get("X-Webhook-Event", "")',
        ),
        (
            fastapi,
            'request.headers.get("x-webhook-id", "")',
            'request.headers.get("x-webhook-event", "")',
        ),
        (
            nextjs,
            'request.headers.get("x-webhook-id")',
            'request.headers.get("x-webhook-event")',
        ),
    )
    for source, id_header, type_header in header_checks:
        assert id_header in source
        assert type_header in source
        assert "hmac" in source or "createHmac" in source
    assert "str(event_id) != request.headers.get" in django
    assert "str(event_id) != request.headers.get" in fastapi
    assert 'event.id !== request.headers.get("x-webhook-id")' in nextjs
    assert 'event.type !== request.headers.get("x-webhook-event")' in nextjs
