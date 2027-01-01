from django.urls import path

from clinic import views

urlpatterns = [
    path("", views.BookingPageView.as_view(), name="booking-page"),
    path("health", views.HealthView.as_view(), name="health"),
    path("doctors", views.DoctorListView.as_view(), name="doctor-list"),
    path("doctors/<int:doctor_id>/availability", views.DoctorAvailabilityView.as_view(), name="doctor-availability"),
    path("appointments", views.AppointmentCreateView.as_view(), name="appointment-create"),
    path("appointments/lookup", views.AppointmentLookupView.as_view(), name="appointment-lookup"),
    path("appointments/<uuid:appointment_id>", views.AppointmentDetailView.as_view(), name="appointment-detail"),
    path("appointments/<uuid:appointment_id>/cancel", views.AppointmentCancelView.as_view(), name="appointment-cancel"),
    path(
        "appointments/<uuid:appointment_id>/reschedule",
        views.AppointmentRescheduleView.as_view(),
        name="appointment-reschedule",
    ),
    path("patients/<uuid:patient_id>/appointments", views.PatientAppointmentsView.as_view(), name="patient-appointments"),
]
