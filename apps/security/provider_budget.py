"""Provider-account capacity reservation; no sender is wired automatically."""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from .models import MailProviderBudget, MailProviderReservation, MailProviderWindow


class Priority(StrEnum):
    SIGN_IN = "sign_in"
    OTHER = "other"


class Admission(StrEnum):
    NEW = "new"
    ALREADY_RESERVED = "already_reserved"
    CAPACITY = "capacity"


@dataclass(frozen=True)
class ProviderWindow:
    starts_at: datetime
    ends_at: datetime
    limit: int
    sign_in_reserve: int

    def valid_at(self, now):
        return (
            timezone.is_aware(self.starts_at)
            and timezone.is_aware(self.ends_at)
            and self.starts_at <= now < self.ends_at
            and type(self.limit) is int
            and 0 < self.limit <= 1_000_000_000
            and type(self.sign_in_reserve) is int
            and 0 <= self.sign_in_reserve <= self.limit
        )


def reserve_provider_send(
    *, scope: str, operation_id: UUID, priority: Priority, units: int,
    daily: ProviderWindow, monthly: ProviderWindow,
) -> Admission:
    """Reserve both windows atomically. Only NEW authorizes a first send.

    Call outside an existing transaction so the reservation commits before any
    provider I/O. Scope identifies a provider account, not its rotating API key.
    Units count all recipients. Operation IDs must be stable for the logical
    send, supplied by trusted app code. Do not derive them from email addresses.
    """
    if (
        not isinstance(scope, str)
        or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", scope)
        or not isinstance(operation_id, UUID)
        or not isinstance(priority, Priority)
        or type(units) is not int
        or not 0 < units <= 1_000_000_000
    ):
        raise ValueError("Invalid provider capacity reservation.")
    with transaction.atomic(durable=True):
        budget, _ = MailProviderBudget.objects.select_for_update().get_or_create(scope=scope)
        if MailProviderReservation.objects.filter(budget=budget, operation_id=operation_id).exists():
            return Admission.ALREADY_RESERVED
        now = timezone.now()
        windows = (("daily", daily), ("monthly", monthly))
        if not all(window.valid_at(now) for _, window in windows):
            raise ValueError("Invalid or expired provider budget window.")
        counters = []
        for kind, window in windows:
            counter, _ = MailProviderWindow.objects.get_or_create(
                budget=budget, kind=kind, starts_at=window.starts_at,
            )
            cap = window.limit
            if priority == Priority.OTHER:
                cap -= window.sign_in_reserve
            if counter.admitted_units + units > cap:
                return Admission.CAPACITY
            counters.append(counter)
        for counter in counters:
            counter.admitted_units += units
            counter.save(update_fields=["admitted_units"])
        MailProviderReservation.objects.create(
            budget=budget, operation_id=operation_id, reserved_at=now,
        )
        return Admission.NEW
