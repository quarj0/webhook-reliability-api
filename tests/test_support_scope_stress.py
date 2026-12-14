"""Deterministic policy stress; no production data or external services."""
import random
import uuid
from itertools import product
from types import SimpleNamespace

from apps.support import conversation_assistance as scope
from apps.support.human import ticket_scope_is_readable
from apps.support.tasks import reply_notification_body


def test_attachment_authorization_randomized_matrix(monkeypatch):
    """10,000 combinations of stored scope, live scope, ownership and revocation."""
    class Query:
        def __init__(self, rows):
            self.rows = rows

        def distinct(self):
            return self

        def count(self):
            return len(self.rows)

    def filter_projects(**kwargs):
        assert kwargs["is_active"]
        assert kwargs["account__is_active"]
        assert kwargs["account__memberships__is_active"]
        return Query(set(kwargs["pk__in"]) & kwargs["account__memberships__user"].projects)

    monkeypatch.setattr(scope, "Project", SimpleNamespace(objects=SimpleNamespace(
        filter=filter_projects)))

    class Messages:
        def filter(self, *args, **kwargs):
            return self

        def exists(self):
            return False

    rng = random.Random(6179)
    ids = [str(uuid.UUID(int=i + 1)) for i in range(20)]
    for _ in range(10_000):
        old = set(rng.sample(ids, rng.randrange(0, 8)))
        current = set(rng.sample(ids, rng.randrange(0, 8)))
        allowed = set(rng.sample(ids, rng.randrange(0, 21)))
        attached = rng.choice([True, False])
        owner = rng.choice([True, True, False])
        user = SimpleNamespace(pk=1, is_authenticated=True, projects=allowed)
        conversation = SimpleNamespace(
            user_id=1 if owner else 2, lookup_context={"authorized_project_ids": list(current)},
            project_id=None, messages=Messages(),
        )
        ticket = SimpleNamespace(
            attached_project_ids=list(old), conversation_id=1 if attached else None,
            conversation=conversation,
        )
        expected = (
            (old | (current if attached else set())).issubset(allowed)
            and (owner or not attached)
        )
        assert ticket_scope_is_readable(user, ticket) == expected


def test_reply_channel_matrix():
    for in_app, email_required in product([True, False], repeat=2):
        ticket = SimpleNamespace(
            in_app=in_app, email_required=email_required, reference="HS-0123456789AB"
        )
        body = reply_notification_body(ticket, "Reply content")
        assert ticket.reference in body
        assert ("Reply content" in body) == (not in_app or email_required)
