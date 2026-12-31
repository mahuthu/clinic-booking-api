# Clinic Booking API

A REST API that lets patients of a small clinic (5 doctors) see a doctor's free
30-minute slots, book one, cancel it, or move it — without creating an account.

> **Live URL:** _to be added after deployment_
> **Stack:** Django REST Framework · PostgreSQL · Docker · GitHub Actions

---

## Section 1 — System Design

### 1.1 Understanding the brief

What the client said, and what I read into it:

| Client said | What it means for the system |
|---|---|
| "5 doctors… want to grow" | Design for one clinic now, but nothing should assume 5 doctors or one site. |
| "Each doctor has set working hours" | Hours differ per doctor **and per weekday**; doctors take lunch breaks and leave. |
| "30-minute slots" | Slots are fixed and aligned (08:00, 08:30…). Not per-service durations — see 1.6. |
| "Once booked, must not be available to others" | Double booking must be impossible **even under concurrent requests**, not just checked in code. |
| "Patients should be able to cancel" | And reschedule. Cancelling frees the slot immediately. |

### 1.2 Models

```
Doctor ──< WorkingHours        (weekday, start_time, end_time)  — many blocks per day
   │  └──< TimeOff             (start, end, reason)             — leave, conferences, half-days
   │
   └──< Appointment >── Patient
          start, end, status (booked | cancelled),
          cancellation_reason, manage_token, created/updated
```

- **Doctor** — name, specialty, active flag.
- **WorkingHours** — one row per working block per weekday. A lunch break is simply
  a gap between two blocks (Mon 08:00–13:00, Mon 14:00–17:00). This avoids a separate
  "Break" model and keeps slot generation to one rule.
- **TimeOff** — a date-time range during which the doctor takes no bookings
  (annual leave, sick day, an afternoon off). Overrides working hours.
- **Patient** — full name, phone (unique, normalised to `+2547…`), email (optional).
- **Appointment** — the booking. Status is `booked` or `cancelled`; cancelled rows are
  kept, never deleted, so the clinic keeps a record.

### 1.3 How availability is computed

Slots are **derived, not stored**. For a doctor on a date:

1. Take that weekday's working blocks and cut them into 30-minute slots.
2. Remove slots that overlap any `TimeOff`.
3. Remove slots held by a `booked` appointment.
4. Remove slots that start in the past or within the minimum notice window (1.5).

*Trade-off:* storing a pre-generated `Slot` table makes "is it free?" a simple lookup, but
every change to hours or leave would have to regenerate rows, and they drift out of
sync. Computing on read is cheap at this scale (≤ ~20 slots/doctor/day) and always
correct. If load grows, the result can be cached per doctor-day and invalidated on write.

### 1.4 Preventing double booking

Checking "is the slot free?" and then saving is a race: two patients can both pass the
check at the same instant. So the guarantee lives in the database:

- A **partial unique constraint** on `(doctor, start)` **where status = 'booked'**.
  The second concurrent insert fails and the API returns `409 Conflict`.
- The constraint ignores cancelled rows, so a cancelled slot can be booked again.
- Booking and rescheduling run inside a transaction.

The application-level checks still run first, so normal users get a clear message;
the constraint is the safety net that makes the rule actually true.

### 1.5 Business rules and decisions

| Rule | Decision | Why |
|---|---|---|
| Booking in the past | Rejected (`400`) | Obvious. |
| Minimum notice | Bookings must start **≥ 60 min from now** (configurable `MIN_BOOKING_NOTICE_MINUTES`) | Gives the clinic time to prepare records and reduces no-shows. |
| Reschedule target | Same validation as a fresh booking, including notice | The brief requires it; a reschedule is effectively a new booking. |
| Cancelling within the hour | **Allowed**, any time before the appointment starts | Appointments are not prepaid; we can't compel attendance. A late cancellation still frees the slot and beats a no-show. |
| Cancel an already-cancelled appointment | `409 Conflict` | Brief requirement. |
| Reschedule a cancelled appointment | `409 Conflict` | Brief requirement. |
| Reschedule mechanics | **Update the existing appointment in place** | Keeps one stable appointment ID the patient and clinic can refer to. *Trade-off:* the previous time is not kept; an audit log is the natural next step (1.7). |
| Timezone | All times are **Africa/Nairobi**, stored timezone-aware | Cloud servers usually run on UTC; naive times would be 3 hours off. |
| Slot alignment | Start must fall on a slot boundary of the doctor's working block | Prevents a booking at 09:10 that blocks two slots. |

### 1.6 No login — identity and privacy

Patients book **without an account**. Signing up is friction for a one-off clinic visit,
and storing passwords is a liability for a small clinic.

- **Minimum data** (Kenya Data Protection Act 2019, data minimisation): name, phone,
  optional email. **No reason for visit** — that is health data and raises obligations.
- **Identity** = phone number. A returning patient is matched by phone, so their
  appointments can be listed (`GET /patients/{id}/appointments`).
- **Security without login:** if cancel/reschedule only needed an appointment ID, anyone
  could cancel someone else's booking by guessing IDs. So every booking returns a random
  **manage token** (in production, sent by SMS); cancel and reschedule require it.
  Appointment IDs are UUIDs, not sequential integers.

*Trade-off:* a lost token means the patient calls the clinic to cancel. Acceptable for
this scope; OTP-by-SMS would replace it as the system grows.

### 1.7 Deliberately out of scope (and how it grows)

- **Services with different durations** (15-min review, 60-min procedure) — would change
  slots from fixed 30-min units to variable-length intervals. Kept out to match the brief.
- **Staff/admin auth** — doctors and schedules are managed via Django admin for now.
- **Notifications** (SMS confirmations/reminders, e.g. Africa's Talking) — the manage
  token flow is designed for it.
- **Audit log** of reschedules/cancellations — for clinical record-keeping.
- **Multiple clinics/branches** — add a `Clinic` model above `Doctor`.

---

## Section 2 — API

_To be completed._

## Section 3 — Deployment & CI/CD

_To be completed._

## Section 4 — AI Reflection

_To be written by me, in my own words, at the end._
