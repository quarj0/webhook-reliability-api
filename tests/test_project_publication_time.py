from datetime import timedelta
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from apps.controlplane.go_fleet_commission import _record_publication
from apps.webhooks.models import Account, Project


class PublicationTests(TestCase):
    def test_only_current_scope_advances(self):
        epoch = uuid4()
        now = timezone.now()
        account = Account.objects.create(name="QA", slug="qa")
        foreign = Account.objects.create(name="Other", slug="other")
        projects = [
            Project.objects.create(
                account=owner, name=str(i), slug=f"test-{i}", django_admission_epoch=handoff,
            )
            for i, (owner, handoff) in enumerate([
                (account, epoch), (account, uuid4()), (foreign, epoch), (account, epoch),
            ])
        ]
        scope = [project.pk for project in projects[:3]]
        _record_publication(account.pk, scope, epoch, now)
        _record_publication(account.pk, scope, epoch, now - timedelta(minutes=1))
        for i, project in enumerate(projects):
            project.refresh_from_db()
            self.assertEqual(project.data_plane_synced_at, now if i == 0 else None)
