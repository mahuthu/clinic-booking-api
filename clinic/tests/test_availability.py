from datetime import timedelta

import pytest

from clinic.models import Appointment, Patient, TimeOff
from clinic.services.availability import available_slots

from .conftest import at


def _book(doctor, start, status=Appointment.Status.BOOKED):
    patient, _ = Patient.objects.get_or_create(phone="+254700000001", defaults={"full_name": "P"})
    a = Appointment(doctor=doctor, patient=patient, start=start, end=start + timedelta(minutes=30), status=status)
    a.issue_token()
    a.save()
    return a


@pytest.mark.django_db
class TestAvailability:
    def test_full_day_is_split_into_30_minute_slots_skipping_lunch(self, doctor, monday):
        slots = available_slots(doctor, monday)
        assert len(slots) == 16  # 10 in the morning block + 6 in the afternoon
        assert slots[0] == at(monday, 8)
        assert slots[-1] == at(monday, 16, 30)
        assert at(monday, 13) not in slots and at(monday, 13, 30) not in slots

    def test_non_working_day_has_no_slots(self, doctor, monday):
        assert available_slots(doctor, monday + timedelta(days=1)) == []

    def test_booked_slot_is_hidden_and_cancelled_slot_is_free(self, doctor, monday):
        _book(doctor, at(monday, 9))
        _book(doctor, at(monday, 10), status=Appointment.Status.CANCELLED)
        slots = available_slots(doctor, monday)
        assert at(monday, 9) not in slots
        assert at(monday, 10) in slots

    def test_time_off_removes_overlapping_slots(self, doctor, monday):
        TimeOff.objects.create(doctor=doctor, start=at(monday, 15), end=at(monday, 17), reason="Half day")
        slots = available_slots(doctor, monday)
        assert at(monday, 14, 30) in slots
        assert not any(s >= at(monday, 15) for s in slots)

    def test_slots_inside_minimum_notice_are_hidden(self, doctor, monday):
        now = at(monday, 9, 10)  # cut-off is 10:10, so the first free slot is 10:30
        slots = available_slots(doctor, monday, now=now)
        assert slots[0] == at(monday, 10, 30)
