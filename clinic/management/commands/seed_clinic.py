"""Create the clinic's 5 doctors with realistic, varied schedules. Safe to run repeatedly."""
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from clinic.models import Doctor, TimeOff, WorkingHours

MON, TUE, WED, THU, FRI, SAT = range(6)
MORNING = (time(8, 0), time(13, 0))
AFTERNOON = (time(14, 0), time(17, 0))  # 13:00-14:00 is lunch

DOCTORS = {
    ("Dr. Amina Odhiambo", "General Practice"): {d: [MORNING, AFTERNOON] for d in (MON, TUE, WED, THU, FRI)},
    ("Dr. Brian Kamau", "Paediatrics"): {**{d: [MORNING, AFTERNOON] for d in (MON, WED, FRI)},
                                          SAT: [(time(9, 0), time(12, 0))]},
    ("Dr. Grace Wanjiru", "Obstetrics & Gynaecology"): {d: [(time(9, 0), time(13, 0)), (time(14, 0), time(16, 0))]
                                                       for d in (TUE, THU)},
    ("Dr. Hassan Ali", "Internal Medicine"): {d: [(time(12, 0), time(16, 0)), (time(16, 30), time(19, 0))]
                                              for d in (MON, TUE, WED, THU)},
    ("Dr. Lucy Chebet", "Dermatology"): {d: [MORNING] for d in (MON, WED, FRI)},
}


class Command(BaseCommand):
    help = "Seed doctors, weekly working hours (with lunch breaks) and a sample leave period."

    @transaction.atomic
    def handle(self, *args, **options):
        for (name, specialty), week in DOCTORS.items():
            doctor, _ = Doctor.objects.update_or_create(name=name, defaults={"specialty": specialty})
            doctor.working_hours.all().delete()
            WorkingHours.objects.bulk_create(
                WorkingHours(doctor=doctor, weekday=day, start_time=s, end_time=e)
                for day, blocks in week.items()
                for s, e in blocks
            )

        # Sample leave: Dr. Kamau is away next Friday.
        kamau = Doctor.objects.get(name="Dr. Brian Kamau")
        today = timezone.localdate()
        friday = today + timedelta(days=(FRI - today.weekday()) % 7 or 7)
        tz = timezone.get_current_timezone()
        TimeOff.objects.filter(doctor=kamau, reason="Annual leave (sample)").delete()
        TimeOff.objects.create(
            doctor=kamau,
            start=datetime.combine(friday, time(0, 0), tzinfo=tz),
            end=datetime.combine(friday + timedelta(days=1), time(0, 0), tzinfo=tz),
            reason="Annual leave (sample)",
        )
        self.stdout.write(self.style.SUCCESS(f"Seeded {len(DOCTORS)} doctors. Dr. Kamau on leave {friday}."))
