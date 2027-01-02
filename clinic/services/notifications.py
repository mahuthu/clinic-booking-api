"""Patient notifications (SMS first, email optional).

Messages are sent only after the database transaction commits, and a failing provider
never undoes a booking: the error is logged and the API response is unaffected.
Backends are chosen by settings so tests and local runs never send real messages.
"""
import logging

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


# --- Message content -----------------------------------------------------------
def _when(appointment) -> str:
    return timezone.localtime(appointment.start).strftime("%a %d %b, %H:%M")


def build_message(event: str, appointment, raw_token: str | None = None) -> tuple[str, str]:
    """Return (subject, body). SMS bodies are kept within one 160-character segment.

    Plain text and no links: carriers filter links more from shared sender IDs. No long
    reference either: the patient identifies a booking by phone number + booking code.
    """
    clinic = settings.CLINIC_NAME
    who = appointment.doctor.name
    if event == "booked":
        subject = f"{clinic}: appointment confirmed"
        body = (
            f"{clinic}: {who}, {_when(appointment)} is confirmed. "
            f"Booking code {raw_token}. Use it with this phone number to change or cancel."
        )
    elif event == "rescheduled":
        subject = f"{clinic}: appointment rescheduled"
        body = f"{clinic}: your appointment with {who} has moved to {_when(appointment)}."
    elif event == "cancelled":
        subject = f"{clinic}: appointment cancelled"
        body = f"{clinic}: your appointment with {who} on {_when(appointment)} is cancelled."
    else:
        raise ValueError(f"Unknown notification event: {event}")
    return subject, body


def manage_link(appointment, raw_token: str | None) -> str | None:
    """Link that opens this booking on the booking page, for email only (never SMS).

    The code sits after '#', so browsers never send it to the server: it stays out of
    nginx logs and Referer headers. Opening the link only *shows* the booking; changing
    or cancelling still needs a click, so mail scanners that pre-open links change nothing.
    """
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    if not (base and raw_token):
        return None
    return f"{base}/#manage/{appointment.id}/{raw_token}"


def build_email_body(event: str, appointment, raw_token: str | None = None) -> tuple[str, str]:
    """Email gets the SMS text plus, on confirmation, a link to change or cancel."""
    subject, body = build_message(event, appointment, raw_token)
    link = manage_link(appointment, raw_token)
    if event == "booked" and link:
        body += (
            f"\n\nTo change or cancel, open: {link}\n"
            "Keep this email private: anyone with this link or code can manage the booking."
        )
    return subject, body


# --- Backends --------------------------------------------------------------------
class ConsoleBackend:
    """Logs instead of sending. Default for local development and always used in tests."""

    def send_sms(self, phone, body):
        logger.info("SMS (not sent) to %s: %s", _mask(phone), body)

    def send_email(self, email, name, subject, body):
        logger.info("Email (not sent) to %s: %s", _mask(email), subject)


class BrevoEmailBackend:
    """Transactional email via Brevo's HTTP API (https://developers.brevo.com)."""

    url = "https://api.brevo.com/v3/smtp/email"

    def send_email(self, email, name, subject, body):
        response = requests.post(
            self.url,
            headers={"api-key": settings.BREVO_API_KEY, "accept": "application/json"},
            json={
                "sender": {"name": settings.CLINIC_NAME, "email": settings.BREVO_SENDER_EMAIL},
                "to": [{"email": email, "name": name}],
                "subject": subject,
                "textContent": body,
            },
            timeout=settings.NOTIFICATION_TIMEOUT_SECONDS,
        )
        response.raise_for_status()


class SmtpEmailBackend:
    """Email over SMTP (Gmail with an app password in production), via Django's mail API."""

    def send_email(self, email, name, subject, body):
        from django.core.mail import EmailMessage

        sender = f"{settings.CLINIC_NAME} <{settings.EMAIL_HOST_USER}>"
        EmailMessage(subject, body, sender, [email]).send(fail_silently=False)
        logger.info("Email sent to %s", _mask(email))


class SavvySmsBackend:
    """Bulk SMS via Savvy (https://sms.savvybulksms.com), a Celcom-style iSMS gateway."""

    url = "https://sms.savvybulksms.com/api/services/sendsms/"

    def send_sms(self, phone, body):
        response = requests.post(
            self.url,
            json={
                "apikey": settings.SAVVY_API_KEY,
                "partnerID": settings.SAVVY_PARTNER_ID,
                "shortcode": settings.SAVVY_SENDER_ID,
                "mobile": phone.lstrip("+"),  # gateway expects 2547XXXXXXXX
                "message": body,
            },
            timeout=settings.NOTIFICATION_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        # The gateway can answer HTTP 200 with a per-message failure code inside the body.
        for item in (response.json() or {}).get("responses", []):
            code = item.get("response-code", item.get("respose-code"))
            if code not in (None, 200, "200"):
                raise RuntimeError(f"Savvy SMS rejected message: {item.get('response-description', code)}")
            logger.info("SMS sent to %s via Savvy, message id %s", _mask(phone), item.get("messageid"))


def _mask(value: str) -> str:
    """Keep personal data out of logs (Data Protection Act): show only the last 3 characters."""
    return f"***{value[-3:]}" if value else ""


def _sms_backend():
    return {"savvy": SavvySmsBackend}.get(settings.SMS_BACKEND, ConsoleBackend)()


def _email_backend():
    return {"brevo": BrevoEmailBackend, "smtp": SmtpEmailBackend}.get(settings.EMAIL_NOTIFICATION_BACKEND, ConsoleBackend)()


# --- Dispatch --------------------------------------------------------------------
def send_notifications(event: str, appointment, raw_token: str | None = None) -> None:
    subject, body = build_message(event, appointment, raw_token)
    patient = appointment.patient
    try:
        _sms_backend().send_sms(patient.phone, body)
    except Exception:
        logger.exception("SMS notification failed for appointment %s (%s)", appointment.id, event)
    if patient.email:
        try:
            subject, email_body = build_email_body(event, appointment, raw_token)
            _email_backend().send_email(patient.email, patient.full_name, subject, email_body)
        except Exception:
            logger.exception("Email notification failed for appointment %s (%s)", appointment.id, event)


def notify_after_commit(event: str, appointment, raw_token: str | None = None) -> None:
    transaction.on_commit(lambda: send_notifications(event, appointment, raw_token))
