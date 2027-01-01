import hashlib
import hmac
import re
import secrets
import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

# No look-alikes (0/O, 1/I/L), so a code read aloud or typed on a phone is unambiguous.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8  # 31^8 ≈ 8.5e11 combinations; lookups also need the phone number and are rate limited


def normalise_code(raw: str | None) -> str:
    """'k7qm-4xtd', 'K7QM 4XTD' and 'K7QM4XTD' are the same code."""
    return re.sub(r"[\s\-]", "", raw or "").upper()


def format_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


class Doctor(models.Model):
    name = models.CharField(max_length=120)
    specialty = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class WorkingHours(models.Model):
    """One working block on a weekday. Several blocks per day model breaks (e.g. lunch)."""

    class Weekday(models.IntegerChoices):
        MONDAY = 0
        TUESDAY = 1
        WEDNESDAY = 2
        THURSDAY = 3
        FRIDAY = 4
        SATURDAY = 5
        SUNDAY = 6

    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="working_hours")
    weekday = models.IntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ["doctor", "weekday", "start_time"]
        verbose_name_plural = "working hours"
        constraints = [
            models.CheckConstraint(
                condition=Q(end_time__gt=models.F("start_time")),
                name="working_hours_end_after_start",
            )
        ]

    def clean(self):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError("End time must be after start time.")
        if self.doctor_id and self.start_time and self.end_time:
            overlapping = WorkingHours.objects.filter(
                doctor_id=self.doctor_id,
                weekday=self.weekday,
                start_time__lt=self.end_time,
                end_time__gt=self.start_time,
            ).exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError("This block overlaps another working block on the same day.")

    def __str__(self):
        return f"{self.doctor} {self.get_weekday_display()} {self.start_time:%H:%M}-{self.end_time:%H:%M}"


class TimeOff(models.Model):
    """Leave or any absence. Overrides working hours for the covered period."""

    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="time_off")
    start = models.DateTimeField()
    end = models.DateTimeField()
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["doctor", "start"]
        verbose_name_plural = "time off"
        constraints = [
            models.CheckConstraint(condition=Q(end__gt=models.F("start")), name="time_off_end_after_start")
        ]

    def __str__(self):
        return f"{self.doctor} off {self.start:%Y-%m-%d %H:%M} to {self.end:%Y-%m-%d %H:%M}"


class Patient(models.Model):
    """Minimal patient record. Identity is the (normalised) phone number; no account or password."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    full_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=16, unique=True)
    email = models.EmailField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.full_name} ({self.phone})"


class Appointment(models.Model):
    class Status(models.TextChoices):
        BOOKED = "booked"
        CANCELLED = "cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    doctor = models.ForeignKey(Doctor, on_delete=models.PROTECT, related_name="appointments")
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="appointments")
    start = models.DateTimeField()
    end = models.DateTimeField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.BOOKED)
    cancellation_reason = models.CharField(max_length=500, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    # SHA-256 of the booking code. The code is shown to the patient once and never stored.
    token_hash = models.CharField(max_length=64, editable=False, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start"]
        constraints = [
            # The real guarantee against double booking, including concurrent requests.
            # Cancelled rows are excluded so a freed slot can be booked again.
            models.UniqueConstraint(
                fields=["doctor", "start"],
                condition=Q(status="booked"),
                name="unique_active_booking_per_doctor_slot",
            ),
            models.CheckConstraint(condition=Q(end__gt=models.F("start")), name="appointment_end_after_start"),
        ]
        indexes = [models.Index(fields=["patient", "start"])]

    def __str__(self):
        return f"{self.patient} with {self.doctor} at {self.start:%Y-%m-%d %H:%M} ({self.status})"

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode()).hexdigest()

    def issue_token(self) -> str:
        """Generate a booking code, store its hash, and return the code formatted as XXXX-XXXX."""
        while True:
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            digest = self.hash_token(code)
            if not Appointment.objects.filter(token_hash=digest).exists():
                break
        self.token_hash = digest
        return format_code(code)

    @classmethod
    def candidate_hashes(cls, raw_code: str | None) -> list[str]:
        """Hashes a submitted code may match. The raw form is kept for long tokens issued
        before short codes existed, which are case-sensitive."""
        if not raw_code:
            return []
        forms = {normalise_code(raw_code), raw_code.strip()}
        return [cls.hash_token(f) for f in forms if f]

    def check_token(self, raw_token: str | None) -> bool:
        if not self.token_hash:
            return False
        return any(hmac.compare_digest(self.token_hash, h) for h in self.candidate_hashes(raw_token))

    @property
    def is_cancelled(self) -> bool:
        return self.status == self.Status.CANCELLED
