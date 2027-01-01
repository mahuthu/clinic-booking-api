from django.utils import timezone
from rest_framework import serializers

from clinic.models import Appointment, Doctor
from clinic.phone import normalise_kenyan_phone


# --- Input -----------------------------------------------------------------------
class BookAppointmentSerializer(serializers.Serializer):
    doctor_id = serializers.IntegerField(min_value=1)
    start = serializers.DateTimeField(help_text="Slot start, ISO 8601. Times without an offset are Nairobi time.")
    full_name = serializers.CharField(max_length=120, trim_whitespace=True)
    phone = serializers.CharField(max_length=20)
    email = serializers.EmailField(required=False, allow_blank=True, default="")

    def validate_full_name(self, value):
        if len(value) < 2:
            raise serializers.ValidationError("Enter the patient's full name.")
        return value

    def validate_phone(self, value):
        try:
            return normalise_kenyan_phone(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))


class CancelAppointmentSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, trim_whitespace=True)


class RescheduleAppointmentSerializer(serializers.Serializer):
    start = serializers.DateTimeField(help_text="New slot start, ISO 8601.")


class LookupSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20, help_text="The phone number used to book.")
    booking_code = serializers.CharField(max_length=64, help_text="e.g. K7QM-4XTD")

    def validate_phone(self, value):
        try:
            return normalise_kenyan_phone(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))


class AvailabilityQuerySerializer(serializers.Serializer):
    date = serializers.DateField(help_text="YYYY-MM-DD")


# --- Output ----------------------------------------------------------------------
class LocalDateTimeField(serializers.DateTimeField):
    """Always render in clinic local time with offset, e.g. 2027-01-05T09:00:00+03:00."""

    def to_representation(self, value):
        return super().to_representation(timezone.localtime(value))


class DoctorSerializer(serializers.ModelSerializer):
    working_days = serializers.SerializerMethodField(help_text="Weekdays worked, 0 = Monday.")

    class Meta:
        model = Doctor
        fields = ["id", "name", "specialty", "working_days"]

    def get_working_days(self, obj) -> list[int]:
        return sorted({wh.weekday for wh in obj.working_hours.all()})


class AppointmentSerializer(serializers.ModelSerializer):
    """Deliberately omits patient phone/email: no endpoint here echoes contact details."""

    doctor = DoctorSerializer(read_only=True)
    patient_id = serializers.UUIDField(source="patient.id", read_only=True)
    patient_name = serializers.CharField(source="patient.full_name", read_only=True)
    start = LocalDateTimeField()
    end = LocalDateTimeField()
    cancelled_at = LocalDateTimeField(allow_null=True)

    class Meta:
        model = Appointment
        fields = [
            "id", "status", "doctor", "patient_id", "patient_name",
            "start", "end", "cancellation_reason", "cancelled_at", "created_at", "updated_at",
        ]


class BookedAppointmentSerializer(AppointmentSerializer):
    booking_code = serializers.SerializerMethodField(
        help_text="Shown once and sent by SMS. Send as X-Booking-Code to view, cancel or reschedule."
    )

    class Meta(AppointmentSerializer.Meta):
        fields = AppointmentSerializer.Meta.fields + ["booking_code"]

    def get_booking_code(self, obj) -> str:
        return self.context["booking_code"]


class SlotSerializer(serializers.Serializer):
    start = LocalDateTimeField()
    end = LocalDateTimeField()


class AvailabilitySerializer(serializers.Serializer):
    doctor = DoctorSerializer()
    date = serializers.DateField()
    slot_minutes = serializers.IntegerField()
    slots = SlotSerializer(many=True)
