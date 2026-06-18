"""
app.py — The whole web application.

Run this with: python app.py
Then open: http://localhost:5000

Every route below renders an HTML page from the templates/ folder.
There's no separate frontend project — Flask IS the frontend here.
"""

from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from database import (
    get_db, init_db, get_rules, buildings_in_order, rooms_in_order, pending_recurring_groups,
    WEEKDAY_NAMES, get_room_hours, get_room_hours_for_weekday, set_room_hours,
)
import permissions
from datetime import datetime, timedelta
import uuid

import os

app = Flask(__name__)
# In production (Railway, Render, etc.), set a SECRET_KEY environment variable.
# Locally it falls back to a dev default.
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-this-in-production")

init_db()  # Creates tables + seed data on first run


# ---------- Helper: who's currently logged in? ----------

def current_user():
    """Reads the logged-in user from the session, or None if not logged in."""
    if "user_id" not in session:
        return None
    conn = get_db()
    user = conn.execute(
        "SELECT * FROM users WHERE id = ?", (session["user_id"],)
    ).fetchone()
    conn.close()
    return user


def visible_building_ids_for(user, conn):
    """
    Parish organists only see their own institution.
    Every other role sees all institutions.
    """
    if user["role"] == "parish_organist":
        return [user["building_id"]] if user["building_id"] else []
    return [b["id"] for b in buildings_in_order(conn)]


# ---------- Login / Logout ----------

@app.route("/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"]
        password = request.form["password"]

        conn = get_db()
        user = conn.execute(
            "SELECT * FROM users WHERE email = ? AND password = ?",
            (email, password)
        ).fetchone()
        conn.close()

        if user:
            session["user_id"] = user["id"]
            return redirect(url_for("dashboard"))
        else:
            return render_template("login.html", error="Invalid email or password.")

    return render_template("login.html", error=None)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- Dashboard (room list page) ----------

@app.route("/dashboard")
def dashboard():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    conn = get_db()
    building_ids = visible_building_ids_for(user, conn)
    rooms = rooms_in_order(conn, building_ids)
    conn.close()

    return render_template(
        "dashboard.html",
        user=user,
        rooms=rooms,
        can_book=permissions.can_book(user["role"]),
        can_mark_maintenance=permissions.can_mark_maintenance(user["role"]),
        can_set_room_hours=permissions.can_set_room_hours(user["role"]),
        can_view_all=permissions.can_view_all_schedules(user["role"]),
        is_admin=permissions.is_admin(user["role"]),
    )


@app.route("/api/room/<int:room_id>")
def api_room_detail(room_id):
    """Returns one room's full organ details as JSON, for the Learn More popup."""
    user = current_user()
    if not user:
        return jsonify({"error": "Not logged in"}), 401

    conn = get_db()
    room = conn.execute("""
        SELECT rooms.*, buildings.name AS building_name
        FROM rooms JOIN buildings ON rooms.building_id = buildings.id
        WHERE rooms.id = ?
    """, (room_id,)).fetchone()
    conn.close()

    if not room:
        return jsonify({"error": "Room not found."}), 404

    return jsonify(dict(room))


# ---------- Calendar (week view) ----------

@app.route("/calendar")
def calendar_view():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    conn = get_db()
    building_ids = visible_building_ids_for(user, conn)
    rooms = rooms_in_order(conn, building_ids)
    conn.close()

    rooms_as_dicts = [dict(r) for r in rooms]

    return render_template(
        "calendar.html",
        user=user,
        rooms=rooms_as_dicts,
        can_book=permissions.can_book(user["role"]),
        can_delete_any=permissions.can_delete_any_reservation(user["role"]),
        can_approve_recurring=permissions.can_approve_recurring(user["role"]),
    )


@app.route("/api/reservations")
def api_reservations():
    """
    Returns reservations as JSON for the calendar to draw.
    Optional query param: room_id.
    Includes pending student recurring requests (approval_status='pending')
    so they show as tentative — but these never block new bookings, that's
    enforced separately in /book.
    """
    user = current_user()
    if not user:
        return jsonify({"error": "Not logged in"}), 401

    room_id = request.args.get("room_id", type=int)

    conn = get_db()
    building_ids = visible_building_ids_for(user, conn)

    if not building_ids:
        conn.close()
        return jsonify([])

    placeholders = ",".join("?" for _ in building_ids)
    query = f"""
        SELECT reservations.*, rooms.name AS room_name, users.name AS user_name,
               rooms.building_id AS building_id
        FROM reservations
        JOIN rooms ON reservations.room_id = rooms.id
        JOIN users ON reservations.user_id = users.id
        WHERE rooms.building_id IN ({placeholders})
    """
    params = list(building_ids)

    if room_id:
        query += " AND reservations.room_id = ?"
        params.append(room_id)

    rows = conn.execute(query, params).fetchall()
    conn.close()

    return jsonify([{
        "id": r["id"],
        "room_id": r["room_id"],
        "room_name": r["room_name"],
        "user_name": r["user_name"],
        "start_time": r["start_time"],
        "end_time": r["end_time"],
        "res_type": r["res_type"],
        "approval_status": r["approval_status"],
        "recurrence_group": r["recurrence_group"],
        "is_mine": r["user_id"] == user["id"],
    } for r in rows])


# ---------- Booking a single (non-recurring) reservation ----------

@app.route("/book", methods=["POST"])
def book_room():
    """Books one single time slot. Always instant — no approval needed."""
    user = current_user()
    if not user:
        return jsonify({"error": "Not logged in"}), 401

    if not permissions.can_book(user["role"]):
        return jsonify({"error": "You do not have permission to book a room."}), 403

    room_id = request.form.get("room_id", type=int)
    start_time = request.form["start_time"]
    end_time = request.form["end_time"]

    conn = get_db()
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()

    if not room:
        conn.close()
        return jsonify({"error": "Room not found."}), 404

    if not permissions.is_scoped_to_building(user["role"], user["building_id"], room["building_id"]):
        conn.close()
        return jsonify({"error": "You can only book rooms in your assigned institution."}), 403

    if not room["is_available"]:
        conn.close()
        return jsonify({"error": "This room is currently marked unavailable."}), 400

    error = _check_within_room_hours(conn, room_id, start_time, end_time)
    if not error:
        error = _check_single_booking_limits(conn, user, start_time, end_time)
    if not error:
        error = _check_conflict(conn, room_id, start_time, end_time, user["role"])

    if error:
        conn.close()
        return jsonify({"error": error}), 400

    conn.execute("""
        INSERT INTO reservations (user_id, room_id, start_time, end_time, res_type, approval_status)
        VALUES (?, ?, ?, ?, 'practice', 'approved')
    """, (user["id"], room_id, start_time, end_time))
    conn.commit()
    conn.close()
    return jsonify({"success": True})


def _check_single_booking_limits(conn, user, start_time, end_time):
    """Student hour/day limits — only applies to single bookings, not recurring."""
    if user["role"] != "student":
        return None

    start_dt = datetime.fromisoformat(start_time)
    end_dt = datetime.fromisoformat(end_time)
    requested_hours = (end_dt - start_dt).total_seconds() / 3600
    advance_days = (start_dt.date() - datetime.now().date()).days

    rules = get_rules(conn)
    if requested_hours > rules["max_hours_per_day"]:
        return f"Students may not book more than {rules['max_hours_per_day']} hours per day."
    if advance_days > rules["max_advance_days"]:
        return f"Students may not book more than {rules['max_advance_days']} days in advance."
    return None


def _check_within_room_hours(conn, room_id, start_time, end_time):
    """
    Returns an error string if the requested time falls outside the
    organ's weekly hours for that weekday. A day with no open/close
    time set means closed all day.
    """
    start_dt = datetime.fromisoformat(start_time)
    end_dt = datetime.fromisoformat(end_time)
    weekday = start_dt.weekday()

    day_hours = get_room_hours_for_weekday(conn, room_id, weekday)
    if not day_hours or not day_hours["open_time"] or not day_hours["close_time"]:
        return f"This organ is not available on {WEEKDAY_NAMES[weekday]}s."

    open_dt = start_dt.replace(
        hour=int(day_hours["open_time"][:2]), minute=int(day_hours["open_time"][3:5]),
        second=0, microsecond=0
    )
    close_dt = start_dt.replace(
        hour=int(day_hours["close_time"][:2]), minute=int(day_hours["close_time"][3:5]),
        second=0, microsecond=0
    )
    if start_dt < open_dt or end_dt > close_dt:
        return (f"This organ is only available {day_hours['open_time']}–{day_hours['close_time']} "
                f"on {WEEKDAY_NAMES[weekday]}s.")
    return None


def _check_conflict(conn, room_id, start_time, end_time, role, exclude_reservation_id=None):
    """
    Returns an error string if this slot conflicts with an existing
    APPROVED reservation and the role can't override. Pending requests
    never count as conflicts — they're tentative, not real holds.
    Used for single bookings, where override means "go ahead anyway."
    """
    if _has_conflict(conn, room_id, start_time, end_time, exclude_reservation_id):
        if not permissions.can_override(role):
            return "That time slot is already booked."
    return None


def _has_conflict(conn, room_id, start_time, end_time, exclude_reservation_id=None):
    """
    Returns True if this slot overlaps an existing APPROVED reservation,
    regardless of override ability. Used for recurring series, where each
    occurrence that conflicts gets skipped (not overridden) and reported —
    even for faculty/admin/parish organist, who could override a single
    booking but shouldn't silently double-book a whole recurring series.
    """
    query = """
        SELECT * FROM reservations
        WHERE room_id = ? AND start_time < ? AND end_time > ?
        AND approval_status = 'approved'
    """
    params = [room_id, end_time, start_time]
    if exclude_reservation_id:
        query += " AND id != ?"
        params.append(exclude_reservation_id)
    return conn.execute(query, params).fetchone() is not None


# ---------- Booking a recurring series ----------

@app.route("/book-recurring", methods=["POST"])
def book_recurring():
    """
    Creates a recurring series. For faculty/parish organist/admin, every
    occurrence is created immediately as 'approved' (skipping any dates
    that conflict, reporting which ones). For students, every occurrence
    is created as 'pending' — visible on the calendar as tentative, but
    not blocking anyone else — until a faculty member or admin approves
    the whole series via /admin/recurring/<group>/approve.

    Student requests are NOT subject to the daily-hour/advance-day limits,
    since approval is the real gate instead.
    """
    user = current_user()
    if not user:
        return jsonify({"error": "Not logged in"}), 401

    if not permissions.can_create_recurring(user["role"]):
        return jsonify({"error": "You do not have permission to create recurring reservations."}), 403

    room_id = request.form.get("room_id", type=int)
    start_time = request.form["start_time"]   # first occurrence start
    end_time = request.form["end_time"]        # first occurrence end
    weeks = request.form.get("weeks", type=int)
    weekday_count = request.form.get("occurrence_count", type=int)  # how many total occurrences

    if not weeks and not weekday_count:
        return jsonify({"error": "Specify how many occurrences to create."}), 400

    conn = get_db()
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if not room:
        conn.close()
        return jsonify({"error": "Room not found."}), 404

    if not permissions.is_scoped_to_building(user["role"], user["building_id"], room["building_id"]):
        conn.close()
        return jsonify({"error": "You can only book rooms in your assigned institution."}), 403

    start_dt = datetime.fromisoformat(start_time)
    end_dt = datetime.fromisoformat(end_time)
    duration = end_dt - start_dt

    occurrence_count = weekday_count or weeks
    needs_approval = permissions.needs_recurring_approval(user["role"])
    status = "pending" if needs_approval else "approved"
    recurrence_group = str(uuid.uuid4())

    created = []
    skipped = []

    for i in range(occurrence_count):
        occ_start = start_dt + timedelta(weeks=i)
        occ_end = occ_start + duration
        occ_start_str = occ_start.strftime("%Y-%m-%dT%H:%M")
        occ_end_str = occ_end.strftime("%Y-%m-%dT%H:%M")

        # An occurrence falling outside the organ's weekly hours is
        # skipped the same way a conflicting date is — never silently
        # booked, never silently dropped without a mention.
        if _check_within_room_hours(conn, room_id, occ_start_str, occ_end_str):
            skipped.append(occ_start.strftime("%a, %b %-d"))
            continue

        # Pending (student) series never block on conflicts — they're
        # tentative by definition; the real conflict check happens at
        # approval time. Approved series (faculty/organist/admin) skip
        # conflicting dates now and report them, regardless of whether
        # the role could otherwise override a single booking — a whole
        # recurring series shouldn't silently double-book over people.
        if not needs_approval:
            if _has_conflict(conn, room_id, occ_start_str, occ_end_str):
                skipped.append(occ_start.strftime("%a, %b %-d"))
                continue

        conn.execute("""
            INSERT INTO reservations
                (user_id, room_id, start_time, end_time, res_type, recurrence_group, approval_status)
            VALUES (?, ?, ?, ?, 'recurring', ?, ?)
        """, (user["id"], room_id, occ_start_str, occ_end_str, recurrence_group, status))
        created.append(occ_start_str)

    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "needs_approval": needs_approval,
        "created_count": len(created),
        "skipped_dates": skipped,
    })


# ---------- Cancelling / deleting a reservation ----------

@app.route("/cancel/<int:reservation_id>", methods=["POST"])
def cancel_reservation(reservation_id):
    """
    Cancel/delete a reservation. You can always cancel your own.
    Faculty, campus safety, parish organists, and admins can delete
    ANY reservation outright — including a single occurrence pulled
    out of someone else's recurring series — but a parish organist's
    reach is still limited to rooms in their own institution, same as
    everywhere else they act.
    """
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    conn = get_db()
    reservation = conn.execute(
        "SELECT reservations.*, rooms.building_id AS building_id FROM reservations "
        "JOIN rooms ON reservations.room_id = rooms.id WHERE reservations.id = ?",
        (reservation_id,)
    ).fetchone()

    if not reservation:
        conn.close()
        return "Reservation not found.", 404

    is_owner = reservation["user_id"] == user["id"]
    has_broad_delete = (
        permissions.can_delete_any_reservation(user["role"])
        and permissions.is_scoped_to_building(user["role"], user["building_id"], reservation["building_id"])
    )

    if not is_owner and not has_broad_delete:
        conn.close()
        return "You do not have permission to cancel this reservation.", 403

    conn.execute("DELETE FROM reservations WHERE id = ?", (reservation_id,))
    conn.commit()
    conn.close()

    if request.referrer and "calendar" in request.referrer:
        return redirect(url_for("calendar_view"))
    if request.referrer and "my-reservations" in request.referrer:
        return redirect(url_for("my_reservations"))
    return redirect(url_for("dashboard"))


# ---------- My Reservations ----------

@app.route("/my-reservations")
def my_reservations():
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    conn = get_db()
    reservations = conn.execute("""
        SELECT reservations.*, rooms.name AS room_name, buildings.name AS building_name
        FROM reservations
        JOIN rooms ON reservations.room_id = rooms.id
        JOIN buildings ON rooms.building_id = buildings.id
        WHERE reservations.user_id = ?
        ORDER BY reservations.start_time
    """, (user["id"],)).fetchall()
    conn.close()

    now_str = datetime.now().strftime("%Y-%m-%dT%H:%M")
    upcoming = [r for r in reservations if r["start_time"] >= now_str]
    past = [r for r in reservations if r["start_time"] < now_str]

    return render_template(
        "my_reservations.html",
        user=user,
        upcoming=upcoming,
        past=list(reversed(past)),
    )


@app.route("/reservations/<int:reservation_id>/update", methods=["POST"])
def update_reservation(reservation_id):
    """Lets the owner adjust the time of their own upcoming reservation."""
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    conn = get_db()
    reservation = conn.execute(
        "SELECT * FROM reservations WHERE id = ?", (reservation_id,)
    ).fetchone()

    if not reservation:
        conn.close()
        return "Reservation not found.", 404
    if reservation["user_id"] != user["id"]:
        conn.close()
        return "You can only adjust your own reservations.", 403

    new_start = request.form["start_time"]
    new_end = request.form["end_time"]

    error = _check_single_booking_limits(conn, user, new_start, new_end)
    if not error:
        error = _check_conflict(conn, reservation["room_id"], new_start, new_end,
                                 user["role"], exclude_reservation_id=reservation_id)

    if error:
        conn.close()
        return redirect(url_for("my_reservations", error=error))

    conn.execute(
        "UPDATE reservations SET start_time = ?, end_time = ? WHERE id = ?",
        (new_start, new_end, reservation_id)
    )
    conn.commit()
    conn.close()
    return redirect(url_for("my_reservations"))


@app.route("/reservations/<int:reservation_id>/book-again", methods=["POST"])
def book_again(reservation_id):
    """Creates a new reservation copying the room/duration of an old one, on a new date."""
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    new_start = request.form["start_time"]
    new_end = request.form["end_time"]

    conn = get_db()
    original = conn.execute(
        "SELECT * FROM reservations WHERE id = ?", (reservation_id,)
    ).fetchone()
    if not original or original["user_id"] != user["id"]:
        conn.close()
        return "Reservation not found.", 404

    error = _check_single_booking_limits(conn, user, new_start, new_end)
    if not error:
        error = _check_conflict(conn, original["room_id"], new_start, new_end, user["role"])

    if error:
        conn.close()
        return redirect(url_for("my_reservations", error=error))

    conn.execute("""
        INSERT INTO reservations (user_id, room_id, start_time, end_time, res_type, approval_status)
        VALUES (?, ?, ?, ?, 'practice', 'approved')
    """, (user["id"], original["room_id"], new_start, new_end))
    conn.commit()
    conn.close()
    return redirect(url_for("my_reservations"))


# ---------- Marking a room unavailable (maintenance, with start/end time) ----------

@app.route("/maintenance/<int:room_id>", methods=["POST"])
def mark_unavailable(room_id):
    """
    Marks a room unavailable for a specific window (like a simple
    reservation) rather than an indefinite on/off toggle. Leaving the
    'until' time blank marks it unavailable indefinitely, until manually
    restored.
    """
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if not permissions.can_mark_maintenance(user["role"]):
        return "You do not have permission to do that.", 403

    conn = get_db()
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if not room:
        conn.close()
        return "Room not found.", 404

    if not permissions.is_scoped_to_building(user["role"], user["building_id"], room["building_id"]):
        conn.close()
        return "You can only manage rooms in your assigned institution.", 403

    reason = request.form.get("reason", "").strip()
    from_time = request.form.get("from_time", "").strip() or None
    until_time = request.form.get("until_time", "").strip() or None

    # Store the window as the reason note's companion fields; from_time
    # isn't used to delay the unavailability (it takes effect now), but
    # it's recorded as part of the reason text so the start is visible.
    if from_time:
        display_reason = (reason or "Maintenance") + f" (from {from_time.replace('T', ' ')})"
    else:
        display_reason = reason or None

    conn.execute(
        "UPDATE rooms SET is_available = 0, unavailable_reason = ?, unavailable_until = ? WHERE id = ?",
        (display_reason, until_time, room_id)
    )
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/maintenance/<int:room_id>/restore", methods=["POST"])
def restore_availability(room_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if not permissions.can_mark_maintenance(user["role"]):
        return "You do not have permission to do that.", 403

    conn = get_db()
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if not permissions.is_scoped_to_building(user["role"], user["building_id"], room["building_id"]):
        conn.close()
        return "You can only manage rooms in your assigned institution.", 403

    conn.execute(
        "UPDATE rooms SET is_available = 1, unavailable_reason = NULL, unavailable_until = NULL WHERE id = ?",
        (room_id,)
    )
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/organs/<int:room_id>/take-out-of-commission", methods=["POST"])
def take_out_of_commission(room_id):
    """
    The Organs (admin room management) page's version of marking a room
    unavailable. Unlike the home screen's quick toggle, this always
    requires a reason — that reason is then shown to everyone, anywhere
    the room appears as unavailable, so people know why before they try
    to book around it.
    """
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if not permissions.can_mark_maintenance(user["role"]):
        return "You do not have permission to do that.", 403

    conn = get_db()
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if not room:
        conn.close()
        return "Room not found.", 404
    if not permissions.is_scoped_to_building(user["role"], user["building_id"], room["building_id"]):
        conn.close()
        return "You can only manage rooms in your assigned institution.", 403

    reason = request.form.get("reason", "").strip()
    if not reason:
        conn.close()
        return "A reason is required to take an organ out of commission.", 400

    until_time = request.form.get("until_time", "").strip() or None

    conn.execute(
        "UPDATE rooms SET is_available = 0, unavailable_reason = ?, unavailable_until = ? WHERE id = ?",
        (reason, until_time, room_id)
    )
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for("admin_dashboard"))


# ---------- Weekly organ hours ----------

@app.route("/admin/rooms/<int:room_id>/hours")
def view_room_hours(room_id):
    """Returns a room's weekly hours as JSON, for the hours-editor popup."""
    user = current_user()
    if not user:
        return jsonify({"error": "Not logged in"}), 401

    conn = get_db()
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if not room:
        conn.close()
        return jsonify({"error": "Room not found."}), 404

    hours = get_room_hours(conn, room_id)
    conn.close()

    return jsonify({
        "room_name": room["name"],
        "hours": [
            {"weekday": h["weekday"], "weekday_name": WEEKDAY_NAMES[h["weekday"]],
             "open_time": h["open_time"], "close_time": h["close_time"]}
            for h in hours
        ]
    })


@app.route("/admin/rooms/<int:room_id>/hours", methods=["POST"])
def update_room_hours(room_id):
    """
    Sets a room's weekly hours. Admin can do this for any room; a
    parish organist only for rooms in their own institution. Expects a
    JSON body: { "hours": [ { "weekday": 0, "open_time": "07:00",
    "close_time": "22:00" }, ... ] } — open_time/close_time can be null
    to mean closed all day on that weekday.

    Any existing reservation (single or recurring occurrence) that
    falls outside the new hours for its weekday is cancelled. Returns a
    summary of what was cancelled and for whom, so the person changing
    the hours can see the impact immediately.
    """
    user = current_user()
    if not user:
        return jsonify({"error": "Not logged in"}), 401
    if not permissions.can_set_room_hours(user["role"]):
        return jsonify({"error": "You do not have permission to set organ hours."}), 403

    conn = get_db()
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if not room:
        conn.close()
        return jsonify({"error": "Room not found."}), 404

    if not permissions.is_scoped_to_building(user["role"], user["building_id"], room["building_id"]):
        conn.close()
        return jsonify({"error": "You can only set hours for rooms in your assigned institution."}), 403

    new_hours = request.json.get("hours", [])
    for h in new_hours:
        set_room_hours(conn, room_id, h["weekday"], h.get("open_time") or None, h.get("close_time") or None)
    conn.commit()

    # Now re-check every existing reservation on this room against the
    # new hours for its weekday, and cancel anything that no longer fits.
    new_hours_by_weekday = {h["weekday"]: h for h in get_room_hours(conn, room_id)}
    reservations = conn.execute("""
        SELECT reservations.*, users.name AS user_name
        FROM reservations JOIN users ON reservations.user_id = users.id
        WHERE reservations.room_id = ?
    """, (room_id,)).fetchall()

    cancelled = []
    for res in reservations:
        start_dt = datetime.fromisoformat(res["start_time"])
        end_dt = datetime.fromisoformat(res["end_time"])
        weekday = start_dt.weekday()
        day_hours = new_hours_by_weekday.get(weekday)

        fits = False
        if day_hours and day_hours["open_time"] and day_hours["close_time"]:
            open_dt = start_dt.replace(
                hour=int(day_hours["open_time"][:2]), minute=int(day_hours["open_time"][3:5]),
                second=0, microsecond=0
            )
            close_dt = start_dt.replace(
                hour=int(day_hours["close_time"][:2]), minute=int(day_hours["close_time"][3:5]),
                second=0, microsecond=0
            )
            if start_dt >= open_dt and end_dt <= close_dt:
                fits = True

        if not fits:
            cancelled.append({
                "reservation_id": res["id"],
                "user_name": res["user_name"],
                "start_time": res["start_time"],
                "end_time": res["end_time"],
            })
            conn.execute("DELETE FROM reservations WHERE id = ?", (res["id"],))

    conn.commit()
    conn.close()
    return jsonify({"success": True, "cancelled": cancelled})


# ---------- Approving / denying recurring requests ----------

@app.route("/approvals")
def approvals():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if not permissions.can_approve_recurring(user["role"]):
        return "You do not have permission to view this page.", 403

    conn = get_db()
    pending = pending_recurring_groups(conn)
    conn.close()

    return render_template("approvals.html", user=user, pending=pending)


@app.route("/approvals/<group_id>/approve", methods=["POST"])
def approve_recurring(group_id):
    user = current_user()
    if not user or not permissions.can_approve_recurring(user["role"]):
        return "You do not have permission to do that.", 403

    conn = get_db()
    occurrences = conn.execute(
        "SELECT * FROM reservations WHERE recurrence_group = ? AND approval_status = 'pending'",
        (group_id,)
    ).fetchall()

    approved_count = 0
    skipped = []

    for occ in occurrences:
        if _has_conflict(conn, occ["room_id"], occ["start_time"], occ["end_time"],
                          exclude_reservation_id=occ["id"]):
            skipped.append(occ["start_time"])
            conn.execute("DELETE FROM reservations WHERE id = ?", (occ["id"],))
        else:
            conn.execute(
                "UPDATE reservations SET approval_status = 'approved' WHERE id = ?", (occ["id"],)
            )
            approved_count += 1

    conn.commit()
    conn.close()
    return redirect(url_for("approvals"))


@app.route("/approvals/<group_id>/deny", methods=["POST"])
def deny_recurring(group_id):
    user = current_user()
    if not user or not permissions.can_approve_recurring(user["role"]):
        return "You do not have permission to do that.", 403

    conn = get_db()
    conn.execute(
        "DELETE FROM reservations WHERE recurrence_group = ? AND approval_status = 'pending'",
        (group_id,)
    )
    conn.commit()
    conn.close()
    return redirect(url_for("approvals"))


# ---------- Admin Dashboard ----------

@app.route("/admin")
def admin_dashboard():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if not permissions.is_admin(user["role"]):
        return "Admin access only.", 403

    conn = get_db()
    users = conn.execute("""
        SELECT users.*, buildings.name AS building_name
        FROM users LEFT JOIN buildings ON users.building_id = buildings.id
        ORDER BY users.role, users.name
    """).fetchall()

    rooms = rooms_in_order(conn)
    buildings = buildings_in_order(conn)
    rules = get_rules(conn)
    conn.close()

    rooms_as_dicts = [dict(r) for r in rooms]

    return render_template(
        "admin.html",
        user=user,
        users=users,
        rooms=rooms_as_dicts,
        buildings=buildings,
        rules=rules,
        roles=["student", "faculty", "campus_safety", "parish_organist", "admin"],
    )


@app.route("/admin/users/<int:user_id>/role", methods=["POST"])
def admin_update_role(user_id):
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return "Admin access only.", 403

    new_role = request.form["role"]
    building_id = request.form.get("building_id") or None

    conn = get_db()
    conn.execute(
        "UPDATE users SET role = ?, building_id = ? WHERE id = ?",
        (new_role, building_id if new_role == "parish_organist" else None, user_id)
    )
    conn.commit()
    conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/users/new", methods=["POST"])
def admin_create_user():
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return "Admin access only.", 403

    name = request.form["name"]
    email = request.form["email"]
    password = request.form["password"]
    role = request.form["role"]
    building_id = request.form.get("building_id") or None

    conn = get_db()
    try:
        conn.execute("""
            INSERT INTO users (name, email, password, role, building_id)
            VALUES (?, ?, ?, ?, ?)
        """, (name, email, password, role, building_id if role == "parish_organist" else None))
        conn.commit()
    except Exception:
        pass  # e.g. duplicate email — silently ignore for this simple version
    conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/users/<int:user_id>/remove", methods=["POST"])
def admin_remove_user(user_id):
    """Removes a user entirely, along with any reservations they made."""
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return "Admin access only.", 403

    if user_id == user["id"]:
        return "You can't remove your own account while logged in as it.", 400

    conn = get_db()
    conn.execute("DELETE FROM reservations WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/rooms/new", methods=["POST"])
def admin_create_room():
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return "Admin access only.", 403

    conn = get_db()
    max_order = conn.execute(
        "SELECT COALESCE(MAX(display_order), -1) FROM rooms WHERE building_id = ?",
        (request.form["building_id"],)
    ).fetchone()[0]

    conn.execute("""
        INSERT INTO rooms (name, building_id, display_order, is_available, organ_name, organ_year,
                            organ_action, organ_pedalboard, organ_manuals, organ_divisions,
                            organ_ranks, organ_stoplist_url, organ_description)
        VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        request.form["name"], request.form["building_id"], max_order + 1,
        request.form.get("organ_name"), request.form.get("organ_year"),
        request.form.get("organ_action"), request.form.get("organ_pedalboard"),
        request.form.get("organ_manuals") or None, request.form.get("organ_divisions") or None,
        request.form.get("organ_ranks") or None, request.form.get("organ_stoplist_url"),
        request.form.get("organ_description"),
    ))
    conn.commit()
    conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/rooms/<int:room_id>/edit", methods=["POST"])
def admin_edit_room(room_id):
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return "Admin access only.", 403

    conn = get_db()
    conn.execute("""
        UPDATE rooms SET organ_name = ?, organ_year = ?, organ_action = ?, organ_pedalboard = ?,
                          organ_manuals = ?, organ_divisions = ?, organ_ranks = ?,
                          organ_stoplist_url = ?, organ_description = ?
        WHERE id = ?
    """, (
        request.form.get("organ_name"), request.form.get("organ_year"),
        request.form.get("organ_action"), request.form.get("organ_pedalboard"),
        request.form.get("organ_manuals") or None, request.form.get("organ_divisions") or None,
        request.form.get("organ_ranks") or None, request.form.get("organ_stoplist_url"),
        request.form.get("organ_description"), room_id,
    ))
    conn.commit()
    conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/buildings/new", methods=["POST"])
def admin_create_building():
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return "Admin access only.", 403

    conn = get_db()
    max_order = conn.execute("SELECT COALESCE(MAX(display_order), -1) FROM buildings").fetchone()[0]
    conn.execute(
        "INSERT INTO buildings (name, display_order) VALUES (?, ?)",
        (request.form["name"], max_order + 1)
    )
    conn.commit()
    conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/buildings/reorder", methods=["POST"])
def admin_reorder_buildings():
    """Accepts an ordered list of building IDs and saves that as the new display order."""
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return jsonify({"error": "Admin access only."}), 403

    ordered_ids = request.json.get("building_ids", [])
    conn = get_db()
    for i, building_id in enumerate(ordered_ids):
        conn.execute("UPDATE buildings SET display_order = ? WHERE id = ?", (i, building_id))
    conn.commit()
    conn.close()
    return jsonify({"success": True})


@app.route("/admin/rooms/reorder", methods=["POST"])
def admin_reorder_rooms():
    """Accepts an ordered list of room IDs (within one building) and saves the order."""
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return jsonify({"error": "Admin access only."}), 403

    ordered_ids = request.json.get("room_ids", [])
    conn = get_db()
    for i, room_id in enumerate(ordered_ids):
        conn.execute("UPDATE rooms SET display_order = ? WHERE id = ?", (i, room_id))
    conn.commit()
    conn.close()
    return jsonify({"success": True})


@app.route("/admin/rules", methods=["POST"])
def admin_update_rules():
    user = current_user()
    if not user or not permissions.is_admin(user["role"]):
        return "Admin access only.", 403

    conn = get_db()
    rules = get_rules(conn)
    conn.execute(
        "UPDATE reservation_rules SET max_hours_per_day = ?, max_advance_days = ? WHERE id = ?",
        (request.form["max_hours_per_day"], request.form["max_advance_days"], rules["id"])
    )
    conn.commit()
    conn.close()
    return redirect(url_for("admin_dashboard"))


# ---------- Data dashboard (faculty / admin analytics) ----------

@app.route("/data")
def data_dashboard():
    """The analytics dashboard page shell. All the actual numbers are
    fetched live by the page's JS from /api/data, so filters can be
    applied without a full page reload."""
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if not permissions.can_view_data_dashboard(user["role"]):
        return "You do not have permission to view this page.", 403

    conn = get_db()
    buildings = buildings_in_order(conn)
    rooms = rooms_in_order(conn)
    conn.close()

    return render_template(
        "data.html",
        user=user,
        buildings=buildings,
        rooms=[dict(r) for r in rooms],
    )


@app.route("/api/data")
def api_data():
    """
    Returns live analytics as JSON, filterable by institution, room,
    and a date range. Covers: organ checkout frequency, most-used
    organs, per-student practice frequency and location, and the
    most active students. Only approved reservations count (pending
    requests aren't real usage yet, and there's no 'denied' status
    retained since denials are deleted outright).
    """
    user = current_user()
    if not user:
        return jsonify({"error": "Not logged in"}), 401
    if not permissions.can_view_data_dashboard(user["role"]):
        return jsonify({"error": "You do not have permission to view this data."}), 403

    building_id = request.args.get("building_id", type=int)
    room_id = request.args.get("room_id", type=int)
    date_from = request.args.get("date_from")  # 'YYYY-MM-DD'
    date_to = request.args.get("date_to")

    conn = get_db()

    where_clauses = ["reservations.approval_status = 'approved'"]
    params = []

    if building_id:
        where_clauses.append("rooms.building_id = ?")
        params.append(building_id)
    if room_id:
        where_clauses.append("reservations.room_id = ?")
        params.append(room_id)
    if date_from:
        where_clauses.append("reservations.start_time >= ?")
        params.append(date_from)
    if date_to:
        where_clauses.append("reservations.start_time <= ?")
        params.append(date_to + "T23:59")

    where_sql = " AND ".join(where_clauses)

    # --- Organ checkout frequency + most-used organs ---
    # (same underlying numbers, ranked, support both the "most used" bar
    # chart and the per-organ checkout-count breakdown)
    organ_rows = conn.execute(f"""
        SELECT
            rooms.id AS room_id, rooms.name AS room_name,
            buildings.name AS building_name,
            COUNT(*) AS checkout_count,
            ROUND(SUM(
                (CAST(strftime('%s', reservations.end_time) AS REAL) -
                 CAST(strftime('%s', reservations.start_time) AS REAL)) / 3600.0
            ), 1) AS total_hours
        FROM reservations
        JOIN rooms ON reservations.room_id = rooms.id
        JOIN buildings ON rooms.building_id = buildings.id
        WHERE {where_sql}
        GROUP BY rooms.id
        ORDER BY checkout_count DESC
    """, params).fetchall()

    # --- Per-student practice frequency + location ---
    student_rows = conn.execute(f"""
        SELECT
            users.id AS user_id, users.name AS user_name,
            rooms.name AS room_name, buildings.name AS building_name,
            COUNT(*) AS session_count,
            ROUND(SUM(
                (CAST(strftime('%s', reservations.end_time) AS REAL) -
                 CAST(strftime('%s', reservations.start_time) AS REAL)) / 3600.0
            ), 1) AS total_hours
        FROM reservations
        JOIN users ON reservations.user_id = users.id
        JOIN rooms ON reservations.room_id = rooms.id
        JOIN buildings ON rooms.building_id = buildings.id
        WHERE {where_sql} AND users.role = 'student'
        GROUP BY users.id, rooms.id
        ORDER BY users.name, session_count DESC
    """, params).fetchall()

    # --- Most active students overall (across all their rooms) ---
    top_students = conn.execute(f"""
        SELECT
            users.id AS user_id, users.name AS user_name,
            COUNT(*) AS session_count,
            ROUND(SUM(
                (CAST(strftime('%s', reservations.end_time) AS REAL) -
                 CAST(strftime('%s', reservations.start_time) AS REAL)) / 3600.0
            ), 1) AS total_hours
        FROM reservations
        JOIN users ON reservations.user_id = users.id
        JOIN rooms ON reservations.room_id = rooms.id
        JOIN buildings ON rooms.building_id = buildings.id
        WHERE {where_sql} AND users.role = 'student'
        GROUP BY users.id
        ORDER BY session_count DESC
    """, params).fetchall()

    conn.close()

    # Group the per-student/per-room rows into one entry per student
    # with a breakdown of which rooms they used, for the detail table.
    students_by_id = {}
    for row in student_rows:
        sid = row["user_id"]
        if sid not in students_by_id:
            students_by_id[sid] = {
                "user_id": sid,
                "user_name": row["user_name"],
                "locations": [],
            }
        students_by_id[sid]["locations"].append({
            "room_name": row["room_name"],
            "building_name": row["building_name"],
            "session_count": row["session_count"],
            "total_hours": row["total_hours"],
        })

    return jsonify({
        "organs": [dict(r) for r in organ_rows],
        "students": list(students_by_id.values()),
        "top_students": [dict(r) for r in top_students],
    })


if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG", "true").lower() == "true"
    app.run(debug=debug)
