from django.contrib import admin

from clinic.models import Appointment, Doctor, Patient, TimeOff, WorkingHours


class WorkingHoursInline(admin.TabularInline):
    model = WorkingHours
    extra = 0


class TimeOffInline(admin.TabularInline):
    model = TimeOff
    extra = 0


@admin.register(Doctor)
class DoctorAdmin(admin.ModelAdmin):
    list_display = ["name", "specialty", "is_active"]
    inlines = [WorkingHoursInline, TimeOffInline]


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ["full_name", "phone", "created_at"]
    search_fields = ["full_name", "phone"]


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ["start", "doctor", "patient", "status"]
    list_filter = ["status", "doctor"]
    date_hierarchy = "start"
    readonly_fields = ["token_hash", "created_at", "updated_at"]


admin.site.register(TimeOff)
