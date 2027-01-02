# Clinic Booking API

A REST API that lets patients of a small clinic (5 doctors) see a doctor's free
30-minute slots, book one, cancel it, or move it — without creating an account.

> **Live:** booking page https://clinic.77-216-128-181.sslip.io · API docs [/docs/](https://clinic.77-216-128-181.sslip.io/docs/)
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
          cancellation_reason, booking_code (hashed), created/updated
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
| Reschedule mechanics | **Update the existing appointment in place** | Keeps one stable appointment ID the patient and clinic can refer to. *Trade-off:* the previous time is not kept; an audit log is the natural next step (1.8). |
| Booking horizon | At most **90 days** ahead (configurable) | Catches typos like year 2207 and keeps schedules realistic. |
| Phone numbers | **Kenyan numbers only**, normalised to `+254…` | Phone is the patient's identity, so `0712…` and `+254 712…` must match. |
| Timezone | All times are **Africa/Nairobi**, stored timezone-aware | Cloud servers usually run on UTC; naive times would be 3 hours off. |
| Slot alignment | Start must fall on a slot boundary of the doctor's working block | Prevents a booking at 09:10 that blocks two slots. |

### 1.6 No login — identity and privacy

Patients book **without an account**. Signing up is friction for a one-off clinic visit,
and storing passwords is a liability for a small clinic.

**Data minimisation is designed in from the start, not added later.** Kenya's Data Protection
Act 2019 requires collecting only what the purpose needs, and it classes health data as
*sensitive personal data* with stricter obligations. Booking a slot doesn't need a patient's
condition, so the system never asks for it:

- **Collected:** full name, phone number, and an optional email. That's all.
- **Not collected:** reason for visit, symptoms or condition. There is no free-text field
  where a patient could type them either. The doctor takes the history during the
  consultation, in the clinical record, which is where that information belongs.
- The API never echoes phone numbers or emails back, and logs mask them (last 3 characters only).
- The one free-text field is the **cancellation reason**. It's optional in spirit, and the form
  asks for a reason for the clinic's planning, not a medical explanation.

**Identity** = phone number. A returning patient is matched by phone, so their appointments
can be listed (`GET /patients/{id}/appointments`).

**Finding and managing a booking: phone number + booking code.** When they book, the patient
gets an 8-character **booking code** such as `K7QM-4XTD`, on screen and by SMS. To change or
cancel, they enter **the phone number they booked with and that code**.

- *Why not the appointment ID?* My first version asked for a 36-character reference plus a
  22-character token. That was secure but unusable for a patient typing on a phone, so I replaced it.
- *Readable on purpose:* no look-alike characters (no `0/O`, `1/I/L`), case-insensitive, and the dash
  is optional. It can be read out to a receptionist over the phone.
- *Security:* 31⁸ ≈ 850 billion possible codes, and a lookup needs the **matching phone number
  too**, with lookups limited to 10 an hour per IP. Every mismatch gives the same error, so the
  response never reveals whether a phone number or code exists. Only a SHA-256 hash of the code is stored.
- *Why not name + phone?* Anyone who knows your number (family, a colleague) could cancel your booking.
- *Why no link in the SMS?* A tap-to-manage link would be easier still, but messages with links
  from a shared sender ID are more likely to be filtered by carriers (see 1.7). Reliable delivery
  of the code matters more.
- *Why not a browser session?* Patients book on one device and cancel on another, or come
  through a receptionist. Phone + code works from any device and any channel (web, USSD, front desk).

*Trade-off:* a lost code means the patient calls the clinic. A one-time code sent by SMS on
request would remove that, at the cost of an SMS per lookup. It's the natural next step.

### 1.7 Notifications

- **SMS is the primary channel** (phone is required; email is optional). The booking
  confirmation SMS is how the patient receives their booking code.
- **Sent after the database commit, never inside it.** A provider outage is logged and
  never rolls back or fails a booking.
- **Pluggable backends** chosen by environment variable: `console` (logs only — the
  default, and always used in tests), Savvy for SMS, and SMTP for email (Gmail with an app
  password in production; a Brevo HTTP backend also exists). Email goes out under the name
  "Tiba Clinic". A real clinic would send from its own domain with SPF/DKIM set up; this
  assessment has no domain of its own, so it uses a Gmail account.
- **No links in SMS.** Without a registered sender ID, messages go out on the provider's
  shared sender, where carriers filter links more aggressively. A branded sender ID needs
  registration with the network operator and is a go-live task, not a code task.
- **Email carries a change/cancel link; SMS never does.** Carrier link filtering is an SMS
  problem, not an email one, so the confirmation email adds a link that opens the booking
  without typing anything. It is no weaker than the code already in the same email, and:
  the code sits after `#`, so browsers never send it to the server (it stays out of nginx
  logs and `Referer` headers) and the page strips it from the address bar; opening the link
  only *shows* the booking, so mail scanners that pre-open links cannot cancel anything;
  and cancelling or rescheduling still needs a click (and a reason to cancel). The link
  stops being useful once the appointment starts. It is only sent when `PUBLIC_BASE_URL` is set.
- **One SMS segment.** Every message is kept within 160 characters (a test checks it), so each
  notification is billed as one SMS, not two.
- **Personal data is masked in logs** (last 3 characters only).

### 1.8 Deliberately out of scope (and how it grows)

- **Services with different durations** (15-min review, 60-min procedure) — would change
  slots from fixed 30-min units to variable-length intervals. Kept out to match the brief.
- **Staff/admin auth** — doctors, hours and leave are managed in Django admin for now.
- **Reminders** (e.g. SMS the day before) — needs a scheduler/queue (Celery, cron).
- **Audit log** of reschedules/cancellations — the trade-off of rescheduling in place.
- **Multiple clinics/branches** — add a `Clinic` model above `Doctor`.
- **Rate limiting** on booking — public, unauthenticated endpoints invite abuse.

---

## Section 2 — API

Interactive docs (Swagger) are served at **`/docs/`**; the OpenAPI schema at `/schema/`.

| Method | Path | Purpose | Success |
|---|---|---|---|
| `GET` | `/doctors` | List active doctors, with the weekdays each works | 200 |
| `GET` | `/doctors/{id}/availability?date=YYYY-MM-DD` | Free 30-min slots | 200 |
| `POST` | `/appointments` | Book a slot | 201 |
| `POST` | `/appointments/lookup` | Find a booking by phone number + booking code | 200 |
| `GET` | `/appointments/{id}` | View one booking (booking code required) | 200 |
| `PATCH` | `/appointments/{id}/cancel` | Cancel with a reason (booking code required) | 200 |
| `PATCH` | `/appointments/{id}/reschedule` | Move to a new slot (booking code required) | 200 |
| `GET` | `/patients/{id}/appointments` | *Bonus:* upcoming bookings, soonest first | 200 |
| `GET` | `/health` | Liveness + DB check, used by the host | 200 |

### Example

```bash
# 1. See free slots
curl "$URL/doctors/1/availability?date=2027-01-05"

# 2. Book one
curl -X POST "$URL/appointments" -H "Content-Type: application/json" -d '{
  "doctor_id": 1, "start": "2027-01-05T09:00:00+03:00",
  "full_name": "Jane Wanjiku", "phone": "0712345678", "email": "jane@example.com"
}'
# -> 201 {"id": "...", "status": "booked", "booking_code": "K7QM-4XTD", ...}

# 3. Later: find it again with phone + code (this is what the booking page does)
curl -X POST "$URL/appointments/lookup" -H "Content-Type: application/json" \
     -d '{"phone": "0712345678", "booking_code": "k7qm4xtd"}'

# 4. Cancel it
curl -X PATCH "$URL/appointments/<id>/cancel" -H "X-Booking-Code: K7QM-4XTD" \
     -H "Content-Type: application/json" -d '{"reason": "Feeling better"}'
```

### Errors

Every error has the same shape, so a client can branch on `code`:

```json
{"error": {"code": "insufficient_notice",
           "message": "Appointments must be booked at least 60 minutes in advance."}}
```

| Status | When | Example `code` |
|---|---|---|
| 400 | Invalid input or a time that can never be booked | `validation_error`, `slot_in_past`, `insufficient_notice`, `outside_working_hours`, `doctor_unavailable` |
| 403 | Missing or wrong booking code | `invalid_token` |
| 404 | Unknown doctor, appointment or patient | `not_found` |
| 409 | Conflicts with current state | `slot_taken`, `already_cancelled`, `appointment_past` |

*Decision:* "slot already taken" is **409**, not 400 — the request was valid, it lost to
another booking. Outside-hours or on-leave is **400** — retrying will never succeed.

### Booking page

`/` serves a small patient-facing page (one Django template, plain CSS and JavaScript, no build
step). It is a thin client over the same public API, so every rule is still enforced by the
server. I added it so the system can be demonstrated the way a clinic would see it.

- **Book:** choose doctor → day (days off are greyed out) → time (grouped morning/afternoon/evening)
  → name and phone. The confirmation shows the booking code, also sent by SMS.
- **Manage a booking:** enter phone number + booking code → see the booking → change time or cancel with a reason.
- Works on a phone first; keyboard accessible; all times shown in Nairobi time whatever the device's timezone.

### Decision: no doctor approval step

Bookings are **confirmed immediately**. The brief says a patient should "pick one, and book it".
An approval step would need a *pending* state (does it hold the slot or not?), leave patients
unsure whether to come, and add work for staff. Doctors and reception see the schedule in
Django admin (`/admin/`), filterable by doctor and date, and manage working hours and leave
there. A front-desk "today's schedule" view is the natural next step.

*Known limitation:* a cancellation made by staff in Django admin doesn't send the patient an SMS.
Staff actions should go through the same booking service as the API.

### Code layout

```
config/            settings (all from environment), URLs
clinic/
  models.py        Doctor, WorkingHours, TimeOff, Patient, Appointment
  services/
    availability.py   slot generation
    booking.py        book / cancel / reschedule rules (all business logic)
    notifications.py  SMS + email, sent after commit
  serializers.py   request validation and response shapes
  views.py         thin HTTP layer
  templates/, static/   patient booking page
  exceptions.py    single error format
  phone.py         Kenyan phone normalisation
  management/commands/seed_clinic.py   5 doctors with varied hours and a leave day
  tests/           pytest suite
```

Views only parse input and shape output; every rule lives in `services/`, so it is tested
directly and could be reused by a USSD or admin interface.

### Tests

70 tests covering slot generation, every booking rule, cancel/reschedule state changes,
booking-code checks and lookup, SMS length, the 1-hour rule, phone normalisation and notification failure handling.
Run against both SQLite and PostgreSQL (92% coverage).

**Concurrency, verified manually:** 10 simultaneous requests for the same slot against
gunicorn (4 workers) + PostgreSQL returned exactly one `201` and nine `409`s.

### Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # DEBUG=1, SQLite by default
set -a; source .env; set +a
python manage.py migrate
python manage.py seed_clinic    # 5 doctors, varied hours, lunch breaks, a leave day
python manage.py runserver      # http://127.0.0.1:8000/docs/
pytest                          # run the test suite
```

Use PostgreSQL by setting `DATABASE_URL=postgres://user:pass@host:5432/db`.

## Section 3 — Deployment & CI/CD

**Live:** https://clinic.77-216-128-181.sslip.io · **Docs:** [/docs/](https://clinic.77-216-128-181.sslip.io/docs/)

### Where it runs

A VPS shared with other production projects, so the deployment is fully isolated:

```
Internet ──HTTPS──► host nginx (80/443, Let's Encrypt) ──► 127.0.0.1:8070 ──► web (gunicorn, Docker)
                                                                               │  private network
                                                                               ▼
                                                                         db (PostgreSQL, no host port)
```

- Own folder (`/root/apps/clinic-booking-api`), own Compose project (`clinic-booking`), own
  network and volume. The app binds to **localhost only**; Postgres publishes **no port**.
- **URL:** the VPS has no spare domain, so I used [sslip.io](https://sslip.io), which resolves
  `clinic.77-216-128-181.sslip.io` to the server's IP. That gives a real hostname, so nginx can
  route it as its own site and Let's Encrypt can issue a certificate. HTTPS matters here: the
  booking code travels in a header. HTTP redirects to HTTPS.
- **Why a VPS, not Render:** Render's free tier sleeps and takes ~30–60 s to wake, which
  looks like an outage to a patient (or a reviewer). The VPS is always on.
- Secrets live only in the server's `.env` (mode 600) and GitHub Actions secrets — never in git.
- The container runs migrations and seeds the 5 doctors on start, as a non-root user.

### Pipeline (GitHub Actions, `.github/workflows/ci.yml`)

| Trigger | Job | What it does |
|---|---|---|
| Pull request into `main` | `test` | Installs deps, checks for missing migrations, runs the pytest suite against **PostgreSQL 17** (same as production), builds the Docker image. |
| Merge (push) to `main` | `test` → `deploy` | Re-runs tests, then SSHes to the VPS and runs `deploy.sh`, then smoke-tests the public `/health`. |

**Branch that deploys:** `main`. It is protected: changes arrive only through a PR, and the
`test` check must pass before merging. Work happens on short-lived branches (`feat/…`, `fix/…`, `ci/…`).

**The pipeline in action:** [PR #3](https://github.com/mahuthu/clinic-booking-api/pull/3) is a
deliberate demonstration. A plausible "cleanup" of the availability query dropped the
`status=booked` filter, so cancelled appointments kept blocking their slot. CI failed on exactly
the two tests that guard that rule, branch protection blocked the merge, the fix commit turned it
green, and the merge deployed automatically.

**`deploy.sh` — deploy with rollback**

1. Takes a lock so two deploys can't overlap.
2. Records the running commit, resets to `origin/main`, rebuilds and restarts the containers.
3. Polls `/health` (which also checks the database) for up to 60 s.
4. If unhealthy, **rolls back** to the recorded commit and rebuilds, and the job fails loudly.

*Known limit:* rollback restores code, not the database. A migration that is not
backwards-compatible would need a manual step — so migrations should stay additive.

**Least-privilege deploy key.** CI's SSH key is installed with
`restrict,command="…/deploy.sh"`: whatever command the key sends, the server runs only the
deploy script — no shell, no port forwarding. On a server shared with other projects, a leaked
CI key can therefore only redeploy this app. The host key is pinned via a `known_hosts` secret.

## Section 4 — AI Reflection

_To be written by me, in my own words, at the end._
