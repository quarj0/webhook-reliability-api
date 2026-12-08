from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from django.db import connections
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from apps.security.models import MailProviderReservation, MailProviderWindow
from apps.security.provider_budget import Admission, Priority, ProviderWindow, reserve_provider_send


class MailProviderBudgetTest(TransactionTestCase):
    def setUp(self):
        self.now = timezone.now()
        self.day = ProviderWindow(self.now, self.now + timedelta(days=1), 4, 2)
        self.month = ProviderWindow(self.now, self.now + timedelta(days=31), 5, 2)

    def reserve(self, priority, *, operation_id=None, units=1, daily=None, scope="fixture"):
        return reserve_provider_send(
            scope=scope, operation_id=operation_id or uuid4(), priority=priority, units=units,
            daily=daily or self.day, monthly=self.month,
        )

    def test_other_mail_cannot_spend_sign_in_headroom(self):
        self.assertIs(self.reserve(Priority.OTHER, units=2), Admission.NEW)
        self.assertIs(self.reserve(Priority.OTHER), Admission.CAPACITY)
        self.assertIs(self.reserve(Priority.SIGN_IN, units=2), Admission.NEW)
        self.assertIs(self.reserve(Priority.SIGN_IN), Admission.CAPACITY)

    def test_logical_retry_is_scoped_to_provider_account(self):
        operation_id = uuid4()
        self.assertIs(self.reserve(Priority.OTHER, operation_id=operation_id), Admission.NEW)
        self.assertIs(
            self.reserve(Priority.OTHER, operation_id=operation_id), Admission.ALREADY_RESERVED,
        )
        self.assertIs(
            self.reserve(Priority.OTHER, operation_id=operation_id, scope="another"), Admission.NEW,
        )
        self.assertEqual(MailProviderReservation.objects.count(), 2)

    def test_monthly_denial_does_not_debit_the_daily_window(self):
        self.month = ProviderWindow(self.month.starts_at, self.month.ends_at, 3, 2)
        self.assertIs(self.reserve(Priority.OTHER), Admission.NEW)
        self.assertIs(self.reserve(Priority.OTHER), Admission.CAPACITY)
        self.assertEqual(
            list(MailProviderWindow.objects.values_list("admitted_units", flat=True)), [1, 1],
        )
        self.assertIs(self.reserve(Priority.SIGN_IN, units=2), Admission.NEW)

    def test_expired_window_rejected(self):
        old_day = ProviderWindow(self.now - timedelta(days=1), self.now, 4, 2)
        with self.assertRaises(ValueError):
            self.reserve(Priority.OTHER, daily=old_day)
        self.assertFalse(MailProviderReservation.objects.exists())

    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_workers_cannot_overbook_headroom(self):
        def reserve_one(_):
            try:
                return self.reserve(Priority.OTHER)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            admissions = list(pool.map(reserve_one, range(8)))
        self.assertEqual(admissions.count(Admission.NEW), 2)
        self.assertEqual(admissions.count(Admission.CAPACITY), 6)
        self.assertEqual(MailProviderReservation.objects.count(), 2)
