"""Domain errors raised by the booking services and mapped to HTTP responses."""


class BookingError(Exception):
    status_code = 400
    code = "booking_error"

    def __init__(self, message, code=None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class InvalidSlot(BookingError):
    """The requested time can never be booked (past, too soon, outside hours, on leave)."""

    status_code = 400
    code = "invalid_slot"


class SlotTaken(BookingError):
    status_code = 409
    code = "slot_taken"


class InvalidState(BookingError):
    """The appointment is in a state that does not allow the action (e.g. already cancelled)."""

    status_code = 409
    code = "invalid_state"


class NotFound(BookingError):
    status_code = 404
    code = "not_found"


class Forbidden(BookingError):
    status_code = 403
    code = "invalid_token"
