"""Slot generation. Slots are derived from schedules on every read, never stored."""
from datetime import date, datetime, timedelta

from django.conf import settings
from django.utils import timezone

from clinic import clock
from clinic.models import Appointment, Doctor, TimeOff


def slot_length() -> timedelta:
    return timedelta(minutes=settings.SLOT_MINUTES)


def earliest_bookable(now: datetime | None = None) -> datetime:
    now = now or clock.now()
    return now + timedelta(minutes=settings.MIN_BOOKING_NOTICE_MINUTES)


def _local(day: date, t) -> datetime:
    return datetime.combine(day, t, tzinfo=timezone.get_current_timezone())


def working_slots(doctor: Doctor, day: date) -> list[datetime]:
    """Every slot start inside the doctor's working blocks for that weekday, ignoring bookings."""
    length = slot_length()
    starts = []
    for block in doctor.working_hours.filter(weekday=day.weekday()):
        cursor, block_end = _local(day, block.start_time), _local(day, block.end_time)
        while cursor + length <= block_end:
            starts.append(cursor)
            cursor += length
    return sorted(starts)


def _time_off_ranges(doctor: Doctor, range_start: datetime, range_end: datetime):
    return list(
        TimeOff.objects.filter(doctor=doctor, start__lt=range_end, end__gt=range_start).values_list("start", "end")
    )


def overlaps_time_off(doctor: Doctor, start: datetime, end: datetime) -> bool:
    return bool(_time_off_ranges(doctor, start, end))


def available_slots(
    doctor: Doctor,
    day: date,
    now: datetime | None = None,
    ignore_appointment: Appointment | None = None,
) -> list[datetime]:
    """Free slot starts for a doctor on a day, in local time.

    `ignore_appointment` treats that appointment's own slot as free, which is what a
    patient rescheduling within the same day expects to see.
    """
    length = slot_length()
    candidates = working_slots(doctor, day)
    if not candidates:
        return []

    day_start, day_end = candidates[0], candidates[-1] + length
    off = _time_off_ranges(doctor, day_start, day_end)

    # Only *booked* appointments hold a slot. Cancelled rows are kept for the record but
    # must not block the slot, or a cancellation would never free it up again.
    booked = Appointment.objects.filter(
        doctor=doctor, status=Appointment.Status.BOOKED, start__gte=day_start, start__lt=day_end
    )
    if ignore_appointment is not None:
        booked = booked.exclude(pk=ignore_appointment.pk)
    taken = set(booked.values_list("start", flat=True))

    cutoff = earliest_bookable(now)
    return [
        s
        for s in candidates
        if s >= cutoff
        and s not in taken
        and not any(off_start < s + length and off_end > s for off_start, off_end in off)
    ]
