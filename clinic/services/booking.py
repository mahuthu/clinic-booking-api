"""Booking rules: book, cancel, reschedule. Views stay thin; all rules live here."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from clinic import clock
from clinic.errors import Forbidden, InvalidSlot, InvalidState, NotFound, SlotTaken
from clinic.models import Appointment, Doctor, Patient
from clinic.services import availability
from clinic.services.notifications import notify_after_commit


@dataclass
class PatientDetails:
    full_name: str
    phone: str  # already normalised
    email: str = ""


def validate_slot(doctor: Doctor, start: datetime, now: datetime, ignore: Appointment | None = None) -> datetime:
    """Raise if `start` cannot be booked with `doctor`. Returns the end of the slot.

    Order matters: the cheapest, most informative checks come first so the patient
    gets the most useful reason.
    """
    if timezone.is_naive(start):
        start = timezone.make_aware(start)
    local_start = timezone.localtime(start)
    end = start + availability.slot_length()

    if not doctor.is_active:
        raise InvalidSlot("This doctor is not currently taking appointments.", code="doctor_inactive")
    if start <= now:
        raise InvalidSlot("That time is in the past.", code="slot_in_past")
    if start < availability.earliest_bookable(now):
        raise InvalidSlot(
            f"Appointments must be booked at least {settings.MIN_BOOKING_NOTICE_MINUTES} minutes in advance.",
            code="insufficient_notice",
        )
    if start > now + timedelta(days=settings.MAX_BOOKING_DAYS_AHEAD):
        raise InvalidSlot(
            f"Appointments can be booked at most {settings.MAX_BOOKING_DAYS_AHEAD} days ahead.",
            code="too_far_ahead",
        )
    if local_start not in availability.working_slots(doctor, local_start.date()):
        raise InvalidSlot(
            f"That time is outside the doctor's working hours or not on a {settings.SLOT_MINUTES}-minute slot "
            "boundary. Check /doctors/{id}/availability for valid times.",
            code="outside_working_hours",
        )
    if availability.overlaps_time_off(doctor, start, end):
        raise InvalidSlot("The doctor is not available at that time.", code="doctor_unavailable")

    clash = Appointment.objects.filter(doctor=doctor, start=start, status=Appointment.Status.BOOKED)
    if ignore is not None:
        clash = clash.exclude(pk=ignore.pk)
    if clash.exists():
        raise SlotTaken("That slot has just been booked. Please choose another.")
    return end


def _upsert_patient(details: PatientDetails) -> Patient:
    patient, created = Patient.objects.get_or_create(
        phone=details.phone, defaults={"full_name": details.full_name, "email": details.email}
    )
    if not created:
        # Keep the latest contact details the patient gave us.
        changed = False
        if details.full_name and details.full_name != patient.full_name:
            patient.full_name, changed = details.full_name, True
        if details.email and details.email != patient.email:
            patient.email, changed = details.email, True
        if changed:
            patient.save(update_fields=["full_name", "email"])
    return patient


def book(doctor_id: int, start: datetime, details: PatientDetails, now: datetime | None = None):
    """Create an appointment. Returns (appointment, raw_manage_token)."""
    now = now or clock.now()
    try:
        doctor = Doctor.objects.get(pk=doctor_id)
    except Doctor.DoesNotExist:
        raise NotFound("Doctor not found.")

    with transaction.atomic():
        end = validate_slot(doctor, start, now)
        patient = _upsert_patient(details)
        appointment = Appointment(doctor=doctor, patient=patient, start=start, end=end)
        raw_token = appointment.issue_token()
        try:
            # Savepoint: if a concurrent request won the race, the DB constraint fires here.
            with transaction.atomic():
                appointment.save()
        except IntegrityError:
            raise SlotTaken("That slot has just been booked. Please choose another.")
        notify_after_commit("booked", appointment, raw_token)
    return appointment, raw_token


def get_owned_appointment(appointment_id, raw_token: str | None, lock: bool = False) -> Appointment:
    """Fetch an appointment and check the caller holds its manage token."""
    qs = Appointment.objects.select_related("doctor", "patient")
    if lock:
        qs = qs.select_for_update()
    try:
        appointment = qs.get(pk=appointment_id)
    except Appointment.DoesNotExist:
        raise NotFound("Appointment not found.")
    if not appointment.check_token(raw_token):
        raise Forbidden("Missing or invalid booking code. Send it in the X-Booking-Code header.")
    return appointment


def find_by_phone_and_code(phone: str, raw_code: str) -> Appointment:
    """How a patient finds their booking: the phone they booked with plus their booking code.

    One generic error for every mismatch, so the response never reveals whether a phone
    number or a code exists.
    """
    appointment = (
        Appointment.objects.select_related("doctor", "patient")
        .filter(token_hash__in=Appointment.candidate_hashes(raw_code), patient__phone=phone)
        .first()
    )
    if appointment is None:
        raise NotFound("No booking matches that phone number and booking code.")
    return appointment


def cancel(appointment_id, raw_token: str | None, reason: str, now: datetime | None = None) -> Appointment:
    """Cancel an appointment. Allowed any time before it starts (no minimum notice)."""
    now = now or clock.now()
    with transaction.atomic():
        appointment = get_owned_appointment(appointment_id, raw_token, lock=True)
        if appointment.is_cancelled:
            raise InvalidState("This appointment is already cancelled.", code="already_cancelled")
        if appointment.start <= now:
            raise InvalidState("This appointment has already started or passed.", code="appointment_past")
        appointment.status = Appointment.Status.CANCELLED
        appointment.cancellation_reason = reason
        appointment.cancelled_at = now
        appointment.save(update_fields=["status", "cancellation_reason", "cancelled_at", "updated_at"])
        notify_after_commit("cancelled", appointment)
    return appointment


def reschedule(appointment_id, raw_token: str | None, new_start: datetime, now: datetime | None = None) -> Appointment:
    """Move an appointment to a new slot, keeping the same appointment id."""
    now = now or clock.now()
    with transaction.atomic():
        appointment = get_owned_appointment(appointment_id, raw_token, lock=True)
        if appointment.is_cancelled:
            raise InvalidState("A cancelled appointment cannot be rescheduled. Please book a new one.",
                               code="already_cancelled")
        if appointment.start <= now:
            raise InvalidState("This appointment has already started or passed.", code="appointment_past")
        if new_start == appointment.start:
            raise InvalidSlot("The appointment is already at that time.", code="same_slot")

        end = validate_slot(appointment.doctor, new_start, now, ignore=appointment)
        # Updating in place frees the old slot and takes the new one in a single statement.
        appointment.start, appointment.end = new_start, end
        try:
            with transaction.atomic():
                appointment.save(update_fields=["start", "end", "updated_at"])
        except IntegrityError:
            raise SlotTaken("That slot has just been booked. Please choose another.")
        notify_after_commit("rescheduled", appointment)
    return appointment


def upcoming_for_patient(patient_id, now: datetime | None = None):
    now = now or clock.now()
    if not Patient.objects.filter(pk=patient_id).exists():
        raise NotFound("Patient not found.")
    return (
        Appointment.objects.filter(patient_id=patient_id, status=Appointment.Status.BOOKED, start__gte=now)
        .select_related("doctor")
        .order_by("start")
    )
