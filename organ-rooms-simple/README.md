# Rhodes STOPS

**S**cheduling **T**ool for **O**rgan **P**ractice **S**essions — a web app
for booking organ practice rooms across Rhodes College and partner
churches in Memphis, TN. Features role-based permissions, a drag-to-select
weekly calendar, recurring reservations with an approval workflow, weekly
organ availability hours, a live analytics data dashboard, and an admin
dashboard. Built with Flask and SQLite — no separate frontend project, no ORM.

---

## Project Structure

```
organ-rooms-simple/
├── app.py                  ← The whole app: routes, login, booking, admin actions
├── database.py             ← Creates the database + seeds real organ/room data
├── permissions.py          ← All role rules in one place
├── static/
│   └── images/
│       └── rhodes-logo.png ← Transparent-background Rhodes shield logo
└── templates/
    ├── _header.html          ← Shared nav header (logo, tabs, user pill)
    ├── base.html              ← Shared layout, design tokens, fonts, modals
    ├── login.html
    ├── dashboard.html         ← Room list, organ "Learn more" popup, mark-unavailable, set hours
    ├── calendar.html          ← Weekly calendar, drag-to-select, recurring booking, approve from calendar
    ├── my_reservations.html   ← Your upcoming/past reservations, adjust time, book again
    ├── approvals.html         ← Faculty/admin approve or deny pending student requests
    ├── data.html              ← Live analytics dashboard (faculty/admin only)
    └── admin.html             ← Admin dashboard (users, organs, display order, rules)
```

A database file (`organ_rooms.db`) is created automatically the first
time you run the app, seeded with your real organ data.

---

## Getting Started

```bash
pip install flask
python3 app.py
```

Then open **http://127.0.0.1:5000** (use `127.0.0.1`, not `localhost`,
if your browser blocks `localhost` for local apps — this is a known
Chrome-on-Mac quirk, not a bug in this app).

### Sample accounts (password: `password123` for all)

| Email                  | Role             | Notes                                  |
|-------------------------|------------------|------------------------------------------|
| alice@school.edu        | student          | recurring requests need approval        |
| bach@school.edu         | faculty          | can override, approve, delete any reservation |
| safety@school.edu       | campus_safety    | can mark rooms unavailable, delete any reservation |
| organist@idlewild.org   | parish_organist  | scoped to Idlewild Presbyterian only    |
| admin@school.edu        | admin            | full access, admin dashboard            |

---

## Your Real Room Data

Seeded directly from `List_of_Organs.xlsx`. Each spreadsheet
"Institution" became a **building/institution** in the app; each
"Room" row became a **room** with its organ's make, year, action type,
pedalboard, manuals, divisions, and ranks attached.

| Institution                  | Rooms                                                |
|-------------------------------|--------------------------------------------------------|
| Rhodes College                 | Concert Hall (McNeil), Practice Room (Hassell), Hardie Auditorium (Southwestern) |
| Idlewild Presbyterian          | Sanctuary, Trippeer Chapel                            |
| Grace-St. Luke's Episcopal      | Sanctuary                                              |
| Germantown Presbyterian        | Sanctuary                                              |

**A note on stoplist links:** the original spreadsheet's "Stoplist"
column was mostly blank or marked "TBD" — there were no real working
links to seed. Instead, each room has an admin-editable description
field (shown in the "Learn more" popup) where you can paste real
stoplist URLs or write your own notes once you have them. Nothing in
the seed data is a placeholder or fabricated link.

You can add more institutions/rooms anytime from the Admin dashboard.

---

## Who Can See and Do What

**The one scoping rule:** Parish organists are restricted to their own
institution everywhere — calendar, booking, maintenance, and deleting
others' reservations. Every other role (student, faculty, campus
safety, admin) sees and can act across **all** institutions; what
differs between those roles is *which actions* they're allowed to
take, not which rooms they can see.

| Action                              | Student | Faculty | Campus Safety | Parish Organist | Admin |
|---------------------------------------|---------|---------|----------------|-------------------|-------|
| View calendar (all institutions)      | ✅      | ✅      | ✅             | own institution only | ✅    |
| Reserve a room (single, instant)      | ✅      | ✅      | ❌             | ✅ (own institution)  | ✅    |
| Request a recurring series            | ✅ (needs approval) | ✅ (instant) | ❌      | ✅ (instant, own institution) | ✅ (instant) |
| Approve/deny recurring requests       | ❌      | ✅      | ❌             | ❌                | ✅    |
| Cancel own reservation                | ✅      | ✅      | ❌             | ✅                | ✅    |
| Delete *any* reservation outright     | ❌      | ✅      | ✅             | ✅ (own institution)  | ✅    |
| Override others' single bookings      | ❌      | ✅      | ❌             | ❌                | ✅    |
| Mark room unavailable                 | ❌      | ❌      | ✅             | ✅ (own institution)  | ✅    |
| See who booked what                   | ❌ (own only) | ✅ | ✅             | ✅ (own institution)  | ✅    |
| Manage users & roles                  | ❌      | ❌      | ❌             | ❌                | ✅    |
| Add/edit rooms, organs & descriptions  | ❌      | ❌      | ❌             | ❌                | ✅    |
| Reorder institutions/rooms             | ❌      | ❌      | ❌             | ❌                | ✅    |
| Set student hour/day limits            | ❌      | ❌      | ❌             | ❌                | ✅    |

---

## Recurring Reservations & the Approval Workflow

This is the most involved feature in the app, so it's worth spelling
out exactly how it behaves:

**Single (one-time) bookings are unchanged for everyone** — instant,
subject to the existing student hour/day limits and conflict checks.
This only changes for recurring requests.

**Faculty, parish organists, and admins**: a recurring request goes
through instantly. Each occurrence is checked against existing
reservations; any date that conflicts is skipped and reported back
(e.g. "Booked 3 occurrences. Could not book: Thu, Jul 9."). This skip
happens even for roles that could normally override a single
booking — a whole recurring series shouldn't silently double-book
over someone just because one person on it has override rights.

**Students**: a recurring request is *not* subject to the daily-hour
or advance-booking-day limits (since approval is the real gate
instead). Every occurrence is created as **pending** and shows on the
calendar in a striped gold pattern — visible to everyone, but it does
**not** block anyone else from booking that same slot while it waits.
A faculty member or admin reviews it on the **Approvals** tab and can:

- **Approve** — each occurrence is re-checked for conflicts at this
  moment (since time has passed and other bookings may have come in).
  Any occurrence that now conflicts is deleted and reported; the rest
  become real, confirmed reservations.
- **Deny** — the whole series is deleted.

---

## Deleting Reservations

Faculty, campus safety, parish organists, and admins can all delete
**any** reservation outright — not just override it, and not just
their own — including pulling a single occurrence out of someone
else's recurring series. On the calendar, clicking any reservation
block opens a detail popup with a delete button if you're either the
owner or hold this broader delete permission. As with everything else,
a parish organist's reach here stops at their own institution.

---

## How the Calendar Works

The Calendar tab shows a week grid, 7am–10pm in 30-minute slots.
Select a room from the dropdown, then click and drag across open slots
to select a time range — a confirmation popup shows the exact
day/time, with an optional "make this recurring" checkbox, before
anything is booked. Existing reservations are drawn as colored blocks:
your own approved bookings in deep red, others' in soft red, and any
pending recurring request in a gold stripe pattern, regardless of
whose it is.

- `GET /api/reservations` returns reservations as JSON for the
  selected room/week, including pending ones, which JavaScript uses
  to paint the calendar.
- `POST /book` handles single bookings; `POST /book-recurring` handles
  recurring requests and returns how many occurrences were created,
  whether they need approval, and which dates were skipped.
- `POST /cancel/<id>` deletes a reservation, available from both the
  calendar's detail popup and the My Reservations page.

---

## My Reservations

A dedicated page (separate from the calendar) listing your own
upcoming and past reservations. From here you can adjust the time of
an upcoming reservation, cancel it, or use "Book again" on a past one
to quickly rebook the same room for a new date.

---

## How the Admin Dashboard Works

Four tabs, switched client-side with no page reload:

- **Users** — change anyone's role inline (selecting "parish_organist"
  reveals an institution dropdown), add a new user, or remove a user
  entirely (also removes their reservations).
- **Organs** — see every organ's details, set weekly availability hours
  (opens a per-weekday time editor; saving cancels any reservations that
  fall outside the new hours and shows you a summary of who was affected),
  take an organ out of commission (requires a reason, which is shown to
  everyone wherever the organ appears), restore it to commission, edit an
  organ's full profile, or add a new organ/institution.
- **Display Order** — drag institutions into the order you want them
  to appear everywhere in the app, and drag organs within any one
  institution into their own order.
- **Reservation Rules** — change the student daily-hour cap and
  advance-booking-day limit (these apply only to single bookings, not
  recurring requests). Takes effect immediately on the next booking
  attempt; no restart needed.

## Weekly Organ Hours

Admins (any organ) and parish organists (their own institution only) can
set per-weekday opening and closing times for each organ. These are the
recurring weekly schedule — separate from the one-off "out of commission"
system for temporary closures. Hours are enforced at booking time (users
can't book outside them) and at the point of changing hours (any existing
reservation that no longer fits is cancelled automatically, with a full
summary of who was affected and when).

## Data Dashboard (faculty / admin)

The **Data** tab in the nav bar opens a live analytics page with filterable
charts and tables covering: organ checkout counts and hours (bar chart +
pie chart), most active students (bar chart), share of student practice
hours by student (pie chart), per-organ checkout detail tables, and a
per-student location breakdown showing exactly where each student has been
practicing and for how long. All charts and tables update immediately when
filters (institution, organ, date range) are changed.

---

## What's Not Built Yet

- Password hashing — passwords are stored in plain text, which is
  fine for local learning but not for anything you'd actually deploy.
- Lesson/recital time-blocking as its own distinct reservation type
  (the `res_type` column already supports it; there's just no UI for
  creating that type specifically yet).
- Faculty "view schedules filtered by a specific student" — the Data
  dashboard shows who practiced where, but there's no calendar view
  filtered per-student.

---

## Suggested Next Steps

1. **Click around as different roles first** — log in as a student and
   request a recurring series, then log in as faculty to approve it,
   then check the calendar as a third role to see the pending-vs-approved
   visual difference. Then check the Data tab to see the session logged.
2. **Try the hours editor** — log in as admin, go to Admin → Organs → Set hours,
   close an organ on Sunday, then try to book that organ on a Sunday as
   a student. Then check what happens if you narrow the hours on a day
   that already has a booking.
3. **Add password hashing** before showing this to anyone else
   (`generate_password_hash` / `check_password_hash` from `werkzeug`,
   which is already installed alongside Flask).
4. **Add email notifications** when a recurring request is approved/denied,
   or when a reservation is cancelled due to hours change.

---

## Deploying to Railway (recommended)

Railway is the fastest way to get this online. Free tier is enough for
internal use across Rhodes and a few partner churches.

### One-time setup

1. Create a free account at [railway.app](https://railway.app)
2. Install the Railway CLI:
   ```
   npm install -g @railway/cli
   ```
3. Log in:
   ```
   railway login
   ```

### Deploy

From inside your `organ-rooms-simple` folder:

```bash
railway init        # creates a new Railway project
railway up          # deploys — Railway detects Flask via requirements.txt automatically
```

Railway will give you a public URL (something like
`organ-rooms-simple-production.up.railway.app`) within a minute or two.

### Add a persistent volume (important — prevents data loss on redeploy)

Without this, your database resets every time you deploy a code change.

1. In the Railway dashboard, open your project → your service → **Volumes**
2. Add a volume, mount path: `/data`
3. In your service's **Variables** tab, add:
   ```
   DB_PATH=/data/organ_rooms.db
   ```

That's it — your database now survives redeploys.

### Set a secure secret key

In your service's **Variables** tab, also add:

```
SECRET_KEY=some-long-random-string-here
```

You can generate one with:
```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

### Environment variables summary

| Variable | Required in prod? | Example value |
|----------|-------------------|---------------|
| `SECRET_KEY` | Yes | `a3f8...` (random hex) |
| `DB_PATH` | Yes (with volume) | `/data/organ_rooms.db` |
| `FLASK_DEBUG` | No (defaults to true locally) | `false` |

### Updating the app

Any time you make changes, just run `railway up` again from the project
folder. Your data is safe on the volume.
