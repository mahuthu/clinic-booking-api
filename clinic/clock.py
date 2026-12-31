"""Single source of "now", so tests can control time without patching Django globally."""
from django.utils import timezone


def now():
    return timezone.now()
