// Patient booking page. A thin client over the public REST API: every rule
// (working hours, notice, double booking) is enforced by the server.

const TZ = "Africa/Nairobi";
const DAYS_AHEAD = 14;
const $ = (id) => document.getElementById(id);

const fmtTime = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hour12: false });
const fmtLong = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit", hour12: false });
const fmtDate = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, weekday: "long", day: "numeric", month: "long", year: "numeric" });
const fmtShort = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, weekday: "short", day: "numeric", month: "short" });
const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// ---------- API ----------
async function api(path, { method = "GET", body, token } = {}) {
  const headers = { Accept: "application/json" };
  if (body) headers["Content-Type"] = "application/json";
  if (token) headers["X-Booking-Code"] = token;
  let res;
  try {
    res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  } catch {
    return { ok: false, status: 0, error: { message: "Can't reach the clinic right now. Check your connection and try again." } };
  }
  const data = await res.json().catch(() => ({}));
  if (res.ok) return { ok: true, status: res.status, data };
  const error = data.error || { message: "Something went wrong. Please try again." };
  if (res.status === 429) error.message = "Too many bookings from this network. Please try again later.";
  return { ok: false, status: res.status, error };
}

// ---------- dates (always in clinic time, whatever the device timezone) ----------
function clinicToday() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(new Date()); // YYYY-MM-DD
}
function addDays(iso, n) {
  const [y, m, d] = iso.split("-").map(Number);
  const t = new Date(Date.UTC(y, m - 1, d + n));
  return t.toISOString().slice(0, 10);
}
function weekdayOf(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7; // 0 = Monday, as the API uses
}
function daysSummary(days) {
  if (!days.length) return "No regular hours";
  const consecutive = days.every((d, i) => i === 0 || d === days[i - 1] + 1);
  if (consecutive && days.length > 2) return `${DOW[days[0]]}–${DOW[days[days.length - 1]]}`;
  return days.map((d) => DOW[d]).join(", ");
}
function partOfDay(iso) {
  const hour = Number(fmtTime.format(new Date(iso)).slice(0, 2));
  return hour < 12 ? "Morning" : hour < 17 ? "Afternoon" : "Evening";
}

// ---------- small DOM helpers ----------
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  node.append(...children);
  return node;
}

function renderDayStrip(container, doctor, groupName, onPick) {
  container.replaceChildren();
  const today = clinicToday();
  for (let i = 0; i < DAYS_AHEAD; i++) {
    const iso = addDays(today, i);
    const [, m, d] = iso.split("-").map(Number);
    const works = doctor.working_days.includes(weekdayOf(iso));
    const input = el("input", { type: "radio", name: groupName, value: iso, disabled: !works,
      "aria-label": `${fmtShort.format(new Date(iso + "T12:00:00+03:00"))}${works ? "" : ", not working"}` });
    input.addEventListener("change", () => onPick(iso));
    container.append(
      el("label", { class: "day choice" }, input,
        el("span", {},
          el("span", { class: "dow", text: i === 0 ? "Today" : DOW[weekdayOf(iso)] }),
          el("span", { class: "dom", text: String(d) }),
          el("span", { class: "mon", text: works ? MON[m - 1] : "Off" })))
    );
  }
}

async function renderSlots(board, doctor, iso, groupName, onPick) {
  board.replaceChildren(el("p", { class: "muted", text: "Finding free times…" }));
  const res = await api(`/doctors/${doctor.id}/availability?date=${iso}`);
  if (!res.ok) {
    board.replaceChildren(el("p", { class: "form-error", text: res.error.message }));
    return;
  }
  const slots = res.data.slots;
  if (!slots.length) {
    board.replaceChildren(el("p", { class: "empty",
      text: `No free times with ${doctor.name} on ${fmtShort.format(new Date(iso + "T12:00:00+03:00"))}. ` +
            "They may be fully booked or away. Try another day." }));
    return;
  }
  const groups = new Map();
  for (const s of slots) {
    const part = partOfDay(s.start);
    if (!groups.has(part)) groups.set(part, []);
    groups.get(part).push(s);
  }
  board.replaceChildren();
  for (const [part, list] of groups) {
    const grid = el("div", { class: "slot-grid" });
    for (const s of list) {
      const input = el("input", { type: "radio", name: groupName, value: s.start, "aria-label": fmtLong.format(new Date(s.start)) });
      input.addEventListener("change", () => onPick(s.start));
      grid.append(el("label", { class: "slot choice" }, input, el("span", { text: fmtTime.format(new Date(s.start)) })));
    }
    board.append(el("div", { class: "slot-group", role: "group", "aria-label": part }, el("h4", { text: part }), grid));
  }
}

function showFieldErrors(details = {}) {
  for (const f of ["full_name", "phone", "email"]) {
    const msg = Array.isArray(details[f]) ? details[f][0] : details[f] || "";
    $(`${f}-error`).textContent = msg;
    $(f).setAttribute("aria-invalid", msg ? "true" : "false");
  }
}

// Shows only the last three digits, e.g. 07•• ••• 217, in case someone else can see the screen.
function maskPhone(raw) {
  const digits = raw.replace(/\D/g, "");
  const local = digits.startsWith("254") ? "0" + digits.slice(3) : digits;
  return local.length >= 6 ? `${local.slice(0, 2)}•• ••• ${local.slice(-3)}` : "your phone";
}

// ---------- views ----------
function showView(name) {
  for (const v of document.querySelectorAll("[data-view]")) v.hidden = v.dataset.view !== name;
  for (const a of document.querySelectorAll("[data-view-link]")) {
    if (a.dataset.viewLink === name) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
}
function routeFromHash() {
  if (location.hash.startsWith("#manage/")) { openFromEmailLink(); return; }
  showView(location.hash === "#manage" ? "manage" : "book");
}
window.addEventListener("hashchange", routeFromHash);

// ---------- booking flow ----------
const book = { doctors: [], doctor: null, day: null, slot: null };

function refreshSteps() {
  const have = { doctor: !!book.doctor, day: !!book.day, slot: !!book.slot };
  for (const step of document.querySelectorAll(".step[data-needs]")) {
    step.classList.toggle("is-waiting", !have[step.dataset.needs]);
  }
  const btn = $("book-button");
  btn.disabled = !book.slot;
  btn.textContent = book.slot
    ? `Book ${fmtTime.format(new Date(book.slot))} on ${fmtShort.format(new Date(book.slot))}`
    : "Choose a time first";
}

async function loadDoctors() {
  const list = $("doctor-list");
  const res = await api("/doctors");
  list.removeAttribute("aria-busy");
  if (!res.ok) {
    list.replaceChildren(el("p", { class: "form-error", text: res.error.message }));
    return;
  }
  book.doctors = res.data;
  list.replaceChildren(...res.data.map((doc) => {
    const input = el("input", { type: "radio", name: "doctor", value: doc.id });
    input.addEventListener("change", () => pickDoctor(doc));
    return el("label", { class: "doctor choice" }, input,
      el("span", {}, el("strong", { text: doc.name }), el("small", { text: `${doc.specialty} · ${daysSummary(doc.working_days)}` })));
  }));
}

function pickDoctor(doc) {
  book.doctor = doc; book.day = null; book.slot = null;
  $("slot-board").replaceChildren(el("p", { class: "muted", text: "Choose a day to see free times." }));
  renderDayStrip($("day-strip"), doc, "day", pickDay);
  refreshSteps();
}

function pickDay(iso) {
  book.day = iso; book.slot = null;
  refreshSteps();
  renderSlots($("slot-board"), book.doctor, iso, "slot", (start) => { book.slot = start; refreshSteps(); });
}

$("book-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!book.slot) return;
  const btn = $("book-button");
  btn.disabled = true; btn.textContent = "Booking…";
  $("book-error").textContent = ""; showFieldErrors();

  const res = await api("/appointments", { method: "POST", body: {
    doctor_id: book.doctor.id, start: book.slot,
    full_name: $("full_name").value.trim(), phone: $("phone").value.trim(), email: $("email").value.trim(),
  } });

  if (!res.ok) {
    if (res.error.code === "validation_error") {
      showFieldErrors(res.error.details);
      $("book-error").textContent = "Check the highlighted details.";
    } else {
      $("book-error").textContent = res.error.message;
      if (res.error.code === "slot_taken" || res.status === 400) pickDay(book.day); // refresh stale times
    }
    refreshSteps();
    return;
  }

  const a = res.data;
  const bookedPhone = $("phone").value.trim();
  $("confirm-doctor").textContent = `${a.doctor.name}, ${a.doctor.specialty}`;
  $("confirm-date").textContent = fmtDate.format(new Date(a.start));
  $("confirm-time").textContent = `${fmtTime.format(new Date(a.start))}–${fmtTime.format(new Date(a.end))}`;
  $("confirm-patient").textContent = a.patient_name;
  $("confirm-sms").textContent = `We've sent a confirmation by SMS to ${maskPhone(bookedPhone)}.`;
  $("confirm-code").textContent = a.booking_code;
  $("book-form").hidden = true;
  const conf = $("confirmation");
  conf.hidden = false; conf.focus();
  $("confirm-manage").onclick = () => { $("m-phone").value = bookedPhone; $("code").value = a.booking_code; location.hash = "#manage"; findBooking(); };
});

$("confirm-again").addEventListener("click", () => {
  $("book-form").reset(); $("book-form").hidden = false; $("confirmation").hidden = true;
  book.doctor = book.day = book.slot = null;
  $("day-strip").replaceChildren(); $("slot-board").replaceChildren();
  refreshSteps(); window.scrollTo({ top: 0 });
});

for (const btn of document.querySelectorAll("[data-copy]")) {
  btn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($(btn.dataset.copy).textContent);
      btn.textContent = "Copied";
      setTimeout(() => (btn.textContent = "Copy"), 1500);
    } catch { /* clipboard blocked: the code is still selectable */ }
  });
}

// ---------- manage flow ----------
const manage = { appt: null, token: null, newSlot: null };

function renderCard(a, notice = "") {
  manage.appt = a;
  const cancelled = a.status === "cancelled";
  $("card-status").textContent = cancelled ? "Cancelled" : "Booked";
  $("card-status").dataset.status = a.status;
  $("card-when").textContent = fmtLong.format(new Date(a.start));
  $("card-doctor").textContent = `${a.doctor.name}, ${a.doctor.specialty}`;
  $("card-cancel-note").hidden = !cancelled;
  $("card-cancel-note").textContent = cancelled ? `Reason given: ${a.cancellation_reason}` : "";
  $("card-actions").hidden = cancelled;
  $("reschedule-form").hidden = true; $("cancel-form").hidden = true;
  $("card-notice").textContent = notice;
  $("booking-card").hidden = false;
}

async function findBooking() {
  $("find-error").textContent = "";
  const phone = $("m-phone").value.trim(), code = $("code").value.trim();
  if (!phone || !code) { $("find-error").textContent = "Enter both your phone number and your booking code."; return; }
  const res = await api("/appointments/lookup", { method: "POST", body: { phone, booking_code: code } });
  if (!res.ok) {
    $("booking-card").hidden = true;
    $("find-error").textContent = res.status === 404
      ? "No booking matches that phone number and code. Use the number you booked with, and check the code in your SMS."
      : res.error.code === "validation_error"
        ? "Enter a valid Kenyan mobile number, e.g. 0712345678."
        : res.error.message;
    return;
  }
  manage.token = code;
  renderCard(res.data);
}
// Email link: #manage/<appointment id>/<code>. Opening it only shows the booking;
// nothing changes until the patient clicks, so mail scanners that pre-open links are harmless.
async function openFromEmailLink() {
  const [, id, code] = location.hash.split("/");
  history.replaceState(null, "", "#manage"); // drop the code from the address bar and history
  showView("manage");
  if (!id || !code) return;
  const res = await api(`/appointments/${encodeURIComponent(id)}`, { token: decodeURIComponent(code) });
  if (!res.ok) {
    $("booking-card").hidden = true;
    $("find-error").textContent = "That link no longer works. Enter your phone number and booking code instead.";
    return;
  }
  manage.token = decodeURIComponent(code);
  renderCard(res.data);
}

$("find-form").addEventListener("submit", (e) => { e.preventDefault(); findBooking(); });

$("open-cancel").addEventListener("click", () => {
  $("reschedule-form").hidden = true; $("cancel-form").hidden = false; $("reason").focus();
});

$("open-reschedule").addEventListener("click", () => {
  $("cancel-form").hidden = true; $("reschedule-form").hidden = false;
  manage.newSlot = null; updateRescheduleButton();
  const doctor = book.doctors.find((d) => d.id === manage.appt.doctor.id) || { ...manage.appt.doctor, working_days: [0, 1, 2, 3, 4, 5, 6] };
  $("re-slot-board").replaceChildren(el("p", { class: "muted", text: "Choose a day to see free times." }));
  renderDayStrip($("re-day-strip"), doctor, "re-day", (iso) => {
    manage.newSlot = null; updateRescheduleButton();
    renderSlots($("re-slot-board"), doctor, iso, "re-slot", (start) => { manage.newSlot = start; updateRescheduleButton(); });
  });
});

function updateRescheduleButton() {
  const btn = $("reschedule-button");
  btn.disabled = !manage.newSlot;
  btn.textContent = manage.newSlot
    ? `Move to ${fmtTime.format(new Date(manage.newSlot))} on ${fmtShort.format(new Date(manage.newSlot))}`
    : "Choose a new time first";
}

$("reschedule-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!manage.newSlot) return;
  $("reschedule-error").textContent = "";
  const res = await api(`/appointments/${manage.appt.id}/reschedule`, { method: "PATCH", token: manage.token, body: { start: manage.newSlot } });
  if (!res.ok) { $("reschedule-error").textContent = res.error.message; return; }
  renderCard(res.data, "Booking moved. We've sent the new time to your phone.");
});

$("cancel-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("cancel-error").textContent = "";
  const reason = $("reason").value.trim();
  if (!reason) { $("cancel-error").textContent = "Enter a reason for cancelling."; return; }
  const res = await api(`/appointments/${manage.appt.id}/cancel`, { method: "PATCH", token: manage.token, body: { reason } });
  if (!res.ok) { $("cancel-error").textContent = res.error.message; return; }
  renderCard(res.data, "Booking cancelled. The time is now free for someone else.");
});

// ---------- start ----------
routeFromHash();
refreshSteps();
loadDoctors();
