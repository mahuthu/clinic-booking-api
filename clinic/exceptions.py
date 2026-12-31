"""One error shape for every failure: {"error": {"code", "message", "details"?}}."""
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler

from clinic.errors import BookingError


def api_exception_handler(exc, context):
    if isinstance(exc, BookingError):
        return Response({"error": {"code": exc.code, "message": exc.message}}, status=exc.status_code)

    response = exception_handler(exc, context)
    if response is None:
        return None  # unexpected error: let Django return a 500 and log it
    if isinstance(exc, ValidationError):
        response.data = {
            "error": {"code": "validation_error", "message": "The request has invalid fields.", "details": response.data}
        }
    else:
        detail = response.data.get("detail", "Request failed.") if isinstance(response.data, dict) else response.data
        code = getattr(exc, "default_code", "error")
        response.data = {"error": {"code": code, "message": str(detail)}}
    return response

