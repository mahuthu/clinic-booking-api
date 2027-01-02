import re
from datetime import timedelta
from unittest import mock

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from clinic.models import Appointment, Patient, TimeOff

from .conftest import at

BOOK = "/appointments"


def book(api, doctor, start, payload, **extra):
    return api.post(BOOK, {"doctor_id": doctor.id, "start": start.isoformat(), **payload, **extra}, format="json")


def availability(api, doctor, day):
    resp = api.get(f"/doctors/{doctor.id}/availability", {"date": day.isoformat()})
    assert resp.status_code == 200, resp.data
    return [s["start"] for s in resp.data["slots"]]


@pytest.mark.django_db
class TestBook:
    def test_books_a_free_slot(self, api, doctor, monday, patient_payload):
        resp = book(api, doctor, at(monday, 9), patient_payload)
        assert resp.status_code == 201, resp.data
        assert resp.data["status"] == "booked"
        assert resp.data["start"] == at(monday, 9).isoformat()
        assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", resp.data["booking_code"])
        assert "phone" not in resp.data  # contact details are never echoed
        assert at(monday, 9).isoformat() not in availability(api, doctor, monday)

    def test_same_slot_cannot_be_booked_twice(self, api, doctor, monday, patient_payload):
        assert book(api, doctor, at(monday, 9), patient_payload).status_code == 201
        other = {"full_name": "John Otieno", "phone": "0722000000"}
        resp = book(api, doctor, at(monday, 9), other)
        assert resp.status_code == 409
        assert resp.data["error"]["code"] == "slot_taken"

    def test_database_rejects_double_booking_even_if_checks_are_bypassed(self, doctor, monday):
        """Simulates the race where two requests both pass validation."""
        patient = Patient.objects.create(full_name="A", phone="+254711111111")
        first = Appointment(doctor=doctor, patient=patient, start=at(monday, 9), end=at(monday, 9, 30))
        first.issue_token()
        first.save()
        second = Appointment(doctor=doctor, patient=patient, start=at(monday, 9), end=at(monday, 9, 30))
        second.issue_token()
        with pytest.raises(IntegrityError), transaction.atomic():
            second.save()

    def test_race_loser_gets_409_not_500(self, api, doctor, monday, patient_payload):
        """Both requests pass validation (as concurrent ones would); the DB constraint decides."""
        assert book(api, doctor, at(monday, 9), patient_payload).status_code == 201
        with mock.patch("clinic.services.booking.validate_slot", return_value=at(monday, 9, 30)):
            resp = book(api, doctor, at(monday, 9), {"full_name": "B Person", "phone": "0733000000"})
        assert resp.status_code == 409
        assert resp.data["error"]["code"] == "slot_taken"
        assert Appointment.objects.filter(status="booked").count() == 1

    @pytest.mark.parametrize(
        "hh,mm,code",
        [
            (7, 30, "outside_working_hours"),   # before opening
            (13, 0, "outside_working_hours"),   # lunch break
            (17, 0, "outside_working_hours"),   # closing time
            (9, 10, "outside_working_hours"),   # not on a slot boundary
        ],
    )
    def test_rejects_times_outside_working_hours(self, api, doctor, monday, patient_payload, hh, mm, code):
        resp = book(api, doctor, at(monday, hh, mm), patient_payload)
        assert resp.status_code == 400
        assert resp.data["error"]["code"] == code

    def test_rejects_non_working_day(self, api, doctor, monday, patient_payload):
        resp = book(api, doctor, at(monday + timedelta(days=1), 9), patient_payload)
        assert resp.status_code == 400

    def test_rejects_past_slot(self, api, doctor, monday, patient_payload, frozen_now):
        frozen_now(at(monday, 12))
        resp = book(api, doctor, at(monday, 9), patient_payload)
        assert resp.status_code == 400
        assert resp.data["error"]["code"] == "slot_in_past"

    def test_rejects_slot_within_one_hour(self, api, doctor, monday, patient_payload, frozen_now):
        frozen_now(at(monday, 8, 45))
        resp = book(api, doctor, at(monday, 9, 30), patient_payload)
        assert resp.status_code == 400
        assert resp.data["error"]["code"] == "insufficient_notice"
        assert book(api, doctor, at(monday, 10), patient_payload).status_code == 201  # 75 min ahead: fine

    def test_rejects_slot_during_leave(self, api, doctor, monday, patient_payload):
        TimeOff.objects.create(doctor=doctor, start=at(monday, 0), end=at(monday + timedelta(days=1), 0))
        resp = book(api, doctor, at(monday, 9), patient_payload)
        assert resp.status_code == 400
        assert resp.data["error"]["code"] == "doctor_unavailable"

    def test_unknown_doctor_is_404(self, api, doctor, monday, patient_payload):
        resp = api.post(BOOK, {"doctor_id": 999, "start": at(monday, 9).isoformat(), **patient_payload}, format="json")
        assert resp.status_code == 404

    def test_validation_errors_name_the_field(self, api, doctor, monday):
        resp = api.post(BOOK, {"doctor_id": doctor.id, "start": "tomorrow", "phone": "12"}, format="json")
        assert resp.status_code == 400
        details = resp.data["error"]["details"]
        assert {"start", "phone", "full_name"} <= set(details)

    def test_returning_patient_is_matched_by_phone(self, api, doctor, monday, patient_payload):
        book(api, doctor, at(monday, 9), patient_payload)
        book(api, doctor, at(monday, 10), {**patient_payload, "phone": "+254 712 345 678"})
        assert Patient.objects.count() == 1
        assert Patient.objects.get().phone == "+254712345678"

    def test_naive_time_is_treated_as_nairobi_time(self, api, doctor, monday, patient_payload):
        resp = book(api, doctor, at(monday, 9).replace(tzinfo=None), patient_payload)
        assert resp.status_code == 201
        assert resp.data["start"].endswith("+03:00")

    def test_confirmation_sent_after_commit_with_token(self, api, doctor, monday, patient_payload,
                                                       django_capture_on_commit_callbacks):
        with mock.patch("clinic.services.notifications.ConsoleBackend.send_sms") as sms:
            with django_capture_on_commit_callbacks(execute=True):
                resp = book(api, doctor, at(monday, 9), patient_payload)
        phone, body = sms.call_args.args
        assert phone == "+254712345678"
        assert resp.data["booking_code"] in body

    def test_failing_sms_provider_does_not_break_booking(self, api, doctor, monday, patient_payload,
                                                         django_capture_on_commit_callbacks):
        with mock.patch("clinic.services.notifications.ConsoleBackend.send_sms", side_effect=RuntimeError("down")):
            with django_capture_on_commit_callbacks(execute=True):
                resp = book(api, doctor, at(monday, 9), patient_payload)
        assert resp.status_code == 201


@pytest.fixture
def booked(api, doctor, monday, patient_payload):
    resp = book(api, doctor, at(monday, 9), patient_payload)
    assert resp.status_code == 201
    return resp.data


def cancel(api, appt, token, reason="Feeling better"):
    return api.patch(f"/appointments/{appt['id']}/cancel", {"reason": reason}, format="json",
                     HTTP_X_BOOKING_CODE=token)


def reschedule(api, appt, token, start):
    return api.patch(f"/appointments/{appt['id']}/reschedule", {"start": start.isoformat()}, format="json",
                     HTTP_X_BOOKING_CODE=token)


@pytest.mark.django_db
class TestCancel:
    def test_cancel_frees_the_slot(self, api, doctor, monday, booked):
        resp = cancel(api, booked, booked["booking_code"])
        assert resp.status_code == 200, resp.data
        assert resp.data["status"] == "cancelled"
        assert resp.data["cancellation_reason"] == "Feeling better"
        assert at(monday, 9).isoformat() in availability(api, doctor, monday)

    def test_cancelling_twice_is_409(self, api, booked):
        cancel(api, booked, booked["booking_code"])
        resp = cancel(api, booked, booked["booking_code"])
        assert resp.status_code == 409
        assert resp.data["error"]["code"] == "already_cancelled"

    @pytest.mark.parametrize("token", [None, "wrong-token"])
    def test_requires_the_manage_token(self, api, booked, token):
        resp = api.patch(f"/appointments/{booked['id']}/cancel", {"reason": "x"}, format="json",
                         **({"HTTP_X_BOOKING_CODE": token} if token else {}))
        assert resp.status_code == 403
        assert Appointment.objects.get(pk=booked["id"]).status == "booked"

    def test_reason_is_required(self, api, booked):
        resp = cancel(api, booked, booked["booking_code"], reason="")
        assert resp.status_code == 400

    def test_can_cancel_within_the_hour(self, api, monday, booked, frozen_now):
        frozen_now(at(monday, 8, 50))  # 10 minutes before the appointment
        assert cancel(api, booked, booked["booking_code"]).status_code == 200

    def test_cannot_cancel_after_it_started(self, api, monday, booked, frozen_now):
        frozen_now(at(monday, 9, 5))
        assert cancel(api, booked, booked["booking_code"]).status_code == 409

    def test_unknown_appointment_is_404(self, api):
        resp = api.patch("/appointments/00000000-0000-0000-0000-000000000000/cancel", {"reason": "x"}, format="json",
                         HTTP_X_BOOKING_CODE="t")
        assert resp.status_code == 404


@pytest.mark.django_db
class TestReschedule:
    def test_moves_appointment_and_frees_old_slot(self, api, doctor, monday, booked):
        resp = reschedule(api, booked, booked["booking_code"], at(monday, 14))
        assert resp.status_code == 200, resp.data
        assert resp.data["id"] == booked["id"]  # same appointment id
        slots = availability(api, doctor, monday)
        assert at(monday, 9).isoformat() in slots
        assert at(monday, 14).isoformat() not in slots

    def test_new_slot_is_validated_like_a_booking(self, api, monday, booked):
        resp = reschedule(api, booked, booked["booking_code"], at(monday, 13))  # lunch
        assert resp.status_code == 400
        assert Appointment.objects.get(pk=booked["id"]).start == at(monday, 9)  # unchanged

    def test_cannot_move_onto_a_taken_slot(self, api, doctor, monday, booked):
        book(api, doctor, at(monday, 10), {"full_name": "John Otieno", "phone": "0722000000"})
        resp = reschedule(api, booked, booked["booking_code"], at(monday, 10))
        assert resp.status_code == 409

    def test_cancelled_appointment_cannot_be_rescheduled(self, api, monday, booked):
        cancel(api, booked, booked["booking_code"])
        resp = reschedule(api, booked, booked["booking_code"], at(monday, 14))
        assert resp.status_code == 409
        assert resp.data["error"]["code"] == "already_cancelled"

    def test_same_slot_is_rejected(self, api, monday, booked):
        assert reschedule(api, booked, booked["booking_code"], at(monday, 9)).status_code == 400

    def test_requires_token(self, api, monday, booked):
        assert reschedule(api, booked, "nope", at(monday, 14)).status_code == 403


@pytest.mark.django_db
class TestPatientAppointments:
    def test_lists_upcoming_booked_appointments_sorted(self, api, doctor, monday, patient_payload):
        later = book(api, doctor, at(monday, 15), patient_payload).data
        sooner = book(api, doctor, at(monday, 8), patient_payload).data
        dropped = book(api, doctor, at(monday, 11), patient_payload).data
        cancel(api, dropped, dropped["booking_code"])
        resp = api.get(f"/patients/{later['patient_id']}/appointments")
        assert resp.status_code == 200
        assert [a["id"] for a in resp.data] == [sooner["id"], later["id"]]

    def test_unknown_patient_is_404(self, api):
        assert api.get("/patients/00000000-0000-0000-0000-000000000000/appointments").status_code == 404


@pytest.mark.django_db
def test_health_and_docs(api):
    assert api.get("/health").status_code == 200
    assert api.get(reverse("schema")).status_code == 200


@pytest.mark.django_db
def test_savvy_backend_sends_expected_payload(settings, doctor, monday):
    from clinic.services.notifications import SavvySmsBackend

    settings.SAVVY_API_KEY, settings.SAVVY_PARTNER_ID, settings.SAVVY_SENDER_ID = "k", "1", "SENDER"
    with mock.patch("clinic.services.notifications.requests.post") as post:
        post.return_value.json.return_value = {"responses": [{"response-code": 200}]}
        SavvySmsBackend().send_sms("+254712345678", "hello")
    payload = post.call_args.kwargs["json"]
    assert payload == {"apikey": "k", "partnerID": "1", "shortcode": "SENDER", "mobile": "254712345678",
                       "message": "hello"}


def test_savvy_backend_raises_on_gateway_rejection(settings):
    from clinic.services.notifications import SavvySmsBackend

    with mock.patch("clinic.services.notifications.requests.post") as post:
        post.return_value.json.return_value = {"responses": [{"response-code": 1004, "response-description": "Low bulk credits"}]}
        with pytest.raises(RuntimeError, match="Low bulk credits"):
            SavvySmsBackend().send_sms("+254712345678", "hello")


def test_smtp_backend_sends_from_clinic_name(settings, mailoutbox):
    from clinic.services.notifications import SmtpEmailBackend

    settings.CLINIC_NAME, settings.EMAIL_HOST_USER = "Tiba Clinic", "clinic@example.com"
    SmtpEmailBackend().send_email("pat@example.com", "Pat", "Booked", "hello")
    [msg] = mailoutbox
    assert msg.from_email == "Tiba Clinic <clinic@example.com>"
    assert msg.to == ["pat@example.com"] and msg.subject == "Booked" and msg.body == "hello"


@pytest.mark.django_db
class TestAppointmentDetail:
    def test_owner_can_view_with_token(self, api, booked):
        resp = api.get(f"/appointments/{booked['id']}", HTTP_X_BOOKING_CODE=booked["booking_code"])
        assert resp.status_code == 200
        assert resp.data["id"] == booked["id"] and "booking_code" not in resp.data

    def test_wrong_token_is_403(self, api, booked):
        assert api.get(f"/appointments/{booked['id']}", HTTP_X_BOOKING_CODE="nope").status_code == 403


@pytest.mark.django_db
def test_doctor_list_includes_working_days(api, doctor):
    resp = api.get("/doctors")
    assert resp.data[0]["working_days"] == [0]


@pytest.mark.django_db
def test_booking_page_renders(api):
    resp = api.get("/")
    assert resp.status_code == 200
    assert b"Book an appointment" in resp.content


@pytest.mark.django_db
class TestLookup:
    def lookup(self, api, phone, code):
        return api.post("/appointments/lookup", {"phone": phone, "booking_code": code}, format="json")

    def test_finds_booking_by_phone_and_code(self, api, booked):
        resp = self.lookup(api, "0712345678", booked["booking_code"])
        assert resp.status_code == 200
        assert resp.data["id"] == booked["id"]

    def test_code_is_case_and_dash_insensitive(self, api, booked):
        messy = booked["booking_code"].lower().replace("-", " ")
        assert self.lookup(api, "+254 712 345 678", messy).status_code == 200

    @pytest.mark.parametrize("phone,code_ok", [("0799999999", True), ("0712345678", False)])
    def test_wrong_phone_or_code_gives_the_same_404(self, api, booked, phone, code_ok):
        code = booked["booking_code"] if code_ok else "AAAA-AAAA"
        resp = self.lookup(api, phone, code)
        assert resp.status_code == 404
        assert resp.data["error"]["message"] == "No booking matches that phone number and booking code."

    def test_code_alone_manages_booking_with_formatting_variations(self, api, monday, booked):
        messy = booked["booking_code"].lower().replace("-", "")
        resp = reschedule(api, booked, messy, at(monday, 14))
        assert resp.status_code == 200

    def test_original_header_name_still_accepted(self, api, booked):
        resp = api.get(f"/appointments/{booked['id']}", HTTP_X_MANAGE_TOKEN=booked["booking_code"])
        assert resp.status_code == 200


@pytest.mark.django_db
def test_legacy_long_tokens_keep_working(api, doctor, monday):
    """Bookings made before short codes still have case-sensitive long tokens."""
    patient = Patient.objects.create(full_name="Old Booking", phone="+254711111111")
    appt = Appointment(doctor=doctor, patient=patient, start=at(monday, 9), end=at(monday, 9, 30))
    legacy = "BEW5S2eWOGh_-4QmX763Vw"
    appt.token_hash = Appointment.hash_token(legacy)
    appt.save()
    assert api.get(f"/appointments/{appt.id}", HTTP_X_BOOKING_CODE=legacy).status_code == 200
    resp = api.post("/appointments/lookup", {"phone": "0711111111", "booking_code": legacy}, format="json")
    assert resp.status_code == 200


def test_confirmation_sms_has_code_but_no_link_or_uuid(doctor, monday):
    from clinic.services.notifications import build_message

    appt = Appointment(doctor=doctor, start=at(monday, 9))
    _, body = build_message("booked", appt, "K7QM-4XTD")
    assert "K7QM-4XTD" in body and "http" not in body and str(appt.id) not in body


@pytest.mark.django_db
@pytest.mark.parametrize("event", ["booked", "rescheduled", "cancelled"])
def test_sms_fits_one_segment_with_longest_doctor_name(settings, event, monday):
    from clinic.models import Doctor
    from clinic.services.notifications import build_message

    settings.CLINIC_NAME = "Tiba Clinic"
    doc = Doctor(name="Dr. Grace Wanjiru-Kiplagat")  # longer than any seeded name
    appt = Appointment(doctor=doc, start=at(monday + timedelta(days=2), 14, 30))  # "Wed 06 Jan, 14:30"
    _, body = build_message(event, appt, "K7QM-4XTD")
    assert len(body) <= 160, (len(body), body)


@pytest.mark.django_db
def test_email_gets_manage_link_but_sms_does_not(settings, api, doctor, monday, patient_payload,
                                                 mailoutbox, django_capture_on_commit_callbacks):
    settings.EMAIL_NOTIFICATION_BACKEND, settings.EMAIL_HOST_USER = "smtp", "clinic@example.com"
    settings.PUBLIC_BASE_URL = "https://clinic.example.com/"
    with mock.patch("clinic.services.notifications.ConsoleBackend.send_sms") as sms:
        with django_capture_on_commit_callbacks(execute=True):
            resp = book(api, doctor, at(monday, 9), patient_payload)
    data = resp.json()
    link = f"https://clinic.example.com/#manage/{data['id']}/{data['booking_code']}"
    [email] = mailoutbox
    assert link in email.body
    sms_body = sms.call_args.args[1]
    assert "http" not in sms_body and data["id"] not in sms_body


def test_no_manage_link_without_public_url(settings, doctor, monday):
    from clinic.services.notifications import build_email_body

    settings.PUBLIC_BASE_URL = ""
    _, body = build_email_body("booked", Appointment(doctor=doctor, start=at(monday, 9)), "K7QM-4XTD")
    assert "http" not in body


@pytest.mark.django_db
def test_opening_manage_link_changes_nothing(api, doctor, monday, patient_payload):
    """What the link does on load: a GET, which must never cancel or move anything."""
    data = book(api, doctor, at(monday, 9), patient_payload).json()
    for _ in range(3):  # e.g. a mail scanner pre-opening the link
        assert api.get(f"/appointments/{data['id']}", HTTP_X_BOOKING_CODE=data["booking_code"]).status_code == 200
    appt = Appointment.objects.get(pk=data["id"])
    assert appt.status == Appointment.Status.BOOKED and appt.start == at(monday, 9)
