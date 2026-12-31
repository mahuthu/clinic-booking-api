from datetime import date, datetime, time, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from clinic import clock
from clinic.models import Doctor, WorkingHours


@pytest.fixture(autouse=True)
def console_notifications(settings):
    settings.SMS_BACKEND = "console"
    settings.EMAIL_NOTIFICATION_BACKEND = "console"
    settings.MIN_BOOKING_NOTICE_MINUTES = 60


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=timezone.get_current_timezone())


@pytest.fixture
def monday() -> date:
    """A Monday well in the future, so 'now' never interferes unless a test sets it."""
    today = timezone.localdate()
    return today + timedelta(days=(7 - today.weekday()) or 7) + timedelta(weeks=1)


@pytest.fixture
def frozen_now(monkeypatch):
    """Call frozen_now(dt) to fix the clock used by the booking services."""

    def freeze(value: datetime):
        monkeypatch.setattr(clock, "now", lambda: value)
        return value

    return freeze


@pytest.fixture
def doctor(db):
    """Mon 08:00-13:00 and 14:00-17:00 (lunch 13:00-14:00). Off every other day."""
    d = Doctor.objects.create(name="Dr. Test", specialty="GP")
    WorkingHours.objects.create(doctor=d, weekday=0, start_time=time(8), end_time=time(13))
    WorkingHours.objects.create(doctor=d, weekday=0, start_time=time(14), end_time=time(17))
    return d


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def patient_payload():
    return {"full_name": "Jane Wanjiku", "phone": "0712345678", "email": "jane@example.com"}
