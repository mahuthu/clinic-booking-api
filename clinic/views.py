from django.conf import settings
from django.db import connection
from django.views.generic import TemplateView
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from clinic.errors import NotFound
from clinic.models import Doctor
from clinic.serializers import (
    AppointmentSerializer,
    AvailabilityQuerySerializer,
    AvailabilitySerializer,
    BookAppointmentSerializer,
    BookedAppointmentSerializer,
    CancelAppointmentSerializer,
    DoctorSerializer,
    LookupSerializer,
    RescheduleAppointmentSerializer,
)
from clinic.services import availability, booking

TOKEN_HEADER = OpenApiParameter(
    "X-Booking-Code", str, OpenApiParameter.HEADER, required=True,
    description="The booking code from the confirmation SMS, e.g. K7QM-4XTD.",
)


def _token(request):
    # X-Manage-Token is the original header name, still accepted.
    return request.headers.get("X-Booking-Code") or request.headers.get("X-Manage-Token")


class HealthView(APIView):
    @extend_schema(exclude=True)
    def get(self, request):
        connection.ensure_connection()
        return Response({"status": "ok"})


class DoctorListView(ListAPIView):
    queryset = Doctor.objects.filter(is_active=True).prefetch_related("working_hours")
    serializer_class = DoctorSerializer
    pagination_class = None


class DoctorAvailabilityView(APIView):
    @extend_schema(parameters=[AvailabilityQuerySerializer], responses=AvailabilitySerializer)
    def get(self, request, doctor_id):
        query = AvailabilityQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            doctor = Doctor.objects.get(pk=doctor_id, is_active=True)
        except Doctor.DoesNotExist:
            raise NotFound("Doctor not found.")
        day = query.validated_data["date"]
        length = availability.slot_length()
        slots = [{"start": s, "end": s + length} for s in availability.available_slots(doctor, day)]
        data = {"doctor": doctor, "date": day, "slot_minutes": int(length.total_seconds() // 60), "slots": slots}
        return Response(AvailabilitySerializer(data).data)


class AppointmentCreateView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "booking"

    @extend_schema(request=BookAppointmentSerializer, responses={201: BookedAppointmentSerializer})
    def post(self, request):
        payload = BookAppointmentSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        appointment, token = booking.book(
            doctor_id=data["doctor_id"],
            start=data["start"],
            details=booking.PatientDetails(full_name=data["full_name"], phone=data["phone"], email=data["email"]),
        )
        body = BookedAppointmentSerializer(appointment, context={"booking_code": token}).data
        return Response(body, status=status.HTTP_201_CREATED)


class AppointmentLookupView(APIView):
    """Find a booking with the phone number used to book and the booking code."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "lookup"

    @extend_schema(request=LookupSerializer, responses=AppointmentSerializer)
    def post(self, request):
        payload = LookupSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        appointment = booking.find_by_phone_and_code(data["phone"], data["booking_code"])
        return Response(AppointmentSerializer(appointment).data)


class AppointmentDetailView(APIView):
    @extend_schema(responses=AppointmentSerializer, parameters=[TOKEN_HEADER])
    def get(self, request, appointment_id):
        appointment = booking.get_owned_appointment(appointment_id, _token(request))
        return Response(AppointmentSerializer(appointment).data)


class AppointmentCancelView(APIView):
    @extend_schema(request=CancelAppointmentSerializer, responses=AppointmentSerializer, parameters=[TOKEN_HEADER])
    def patch(self, request, appointment_id):
        payload = CancelAppointmentSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        appointment = booking.cancel(appointment_id, _token(request), payload.validated_data["reason"])
        return Response(AppointmentSerializer(appointment).data)


class AppointmentRescheduleView(APIView):
    @extend_schema(request=RescheduleAppointmentSerializer, responses=AppointmentSerializer, parameters=[TOKEN_HEADER])
    def patch(self, request, appointment_id):
        payload = RescheduleAppointmentSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        appointment = booking.reschedule(appointment_id, _token(request), payload.validated_data["start"])
        return Response(AppointmentSerializer(appointment).data)


class PatientAppointmentsView(APIView):
    @extend_schema(responses=AppointmentSerializer(many=True))
    def get(self, request, patient_id):
        appointments = booking.upcoming_for_patient(patient_id)
        return Response(AppointmentSerializer(appointments, many=True).data)


class BookingPageView(TemplateView):
    """Patient-facing booking page. A thin client over the same public API."""

    template_name = "clinic/booking.html"

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "clinic_name": settings.CLINIC_NAME}
