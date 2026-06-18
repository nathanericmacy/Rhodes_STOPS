"""
database.py — Sets up the SQLite database using plain SQL.

No ORM here on purpose: every table and every column is something
you typed yourself, so there's nothing hidden to learn later.
"""

import sqlite3
import os

# In production (Railway etc.), set DB_PATH to a location on your
# persistent volume, e.g. /data/organ_rooms.db
# Locally it defaults to a file in this folder.
DB_NAME = os.environ.get("DB_PATH", "organ_rooms.db")


def get_db():
    """Open a connection to the database file. SQLite lives in one file."""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row  # Lets us access columns by name, e.g. row["name"]
    return conn


def init_db():
    """
    Creates all tables if they don't already exist, and seeds real
    organ/room data plus a few sample user accounts.
    """
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN
                ('student', 'faculty', 'campus_safety', 'parish_organist', 'admin')),
            building_id INTEGER,
            FOREIGN KEY (building_id) REFERENCES buildings(id)
        )
    """)

    # "Buildings" here represent institutions (Rhodes College, a parish, etc.)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS buildings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            display_order INTEGER NOT NULL DEFAULT 0
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS rooms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            building_id INTEGER NOT NULL,
            display_order INTEGER NOT NULL DEFAULT 0,
            is_available INTEGER NOT NULL DEFAULT 1,
            unavailable_reason TEXT,
            unavailable_until TEXT,
            organ_name TEXT,
            organ_year TEXT,
            organ_action TEXT,
            organ_pedalboard TEXT,
            organ_manuals INTEGER,
            organ_divisions INTEGER,
            organ_ranks INTEGER,
            organ_stoplist_url TEXT,
            organ_description TEXT,
            FOREIGN KEY (building_id) REFERENCES buildings(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            room_id INTEGER NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            res_type TEXT NOT NULL DEFAULT 'practice',
            recurrence_group TEXT,
            approval_status TEXT NOT NULL DEFAULT 'approved',
            notes TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (room_id) REFERENCES rooms(id)
        )
    """)

    # Lets admins change the student hour/day limits without touching code
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reservation_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            max_hours_per_day REAL NOT NULL DEFAULT 3,
            max_advance_days INTEGER NOT NULL DEFAULT 7
        )
    """)

    # Weekly availability windows per room. One row per room per weekday
    # (0=Monday ... 6=Sunday). open_time/close_time are 'HH:MM' strings;
    # both NULL means the organ is closed all day on that weekday.
    # This is separate from the one-off "out of commission" system —
    # hours are the recurring weekly schedule, out-of-commission is for
    # temporary closures (tuning, repair, etc.) on top of those hours.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS room_hours (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL,
            weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
            open_time TEXT,
            close_time TEXT,
            FOREIGN KEY (room_id) REFERENCES rooms(id),
            UNIQUE(room_id, weekday)
        )
    """)

    conn.commit()

    # --- Seed starter data, only if the tables are empty ---
    cur.execute("SELECT COUNT(*) FROM buildings")
    if cur.fetchone()[0] == 0:
        _seed_organs_and_buildings(cur)
        _seed_sample_users(cur)
        _seed_default_room_hours(cur)
        cur.execute("INSERT INTO reservation_rules (max_hours_per_day, max_advance_days) VALUES (3, 7)")
        conn.commit()

    conn.close()


def _seed_organs_and_buildings(cur):
    """
    Real data from List_of_Organs.xlsx (Institution/Building/Room columns
    combined into "<Room> (<Building>)" for the room name, matching how
    it reads on the original spreadsheet). Where the spreadsheet said
    "TBD" for organ name or stoplist, that's preserved as-is rather than
    invented — an admin can fill in real details later from the Rooms tab.
    """
    organs = [
        {"institution": "Rhodes College", "room": "Concert Hall (McNeil)",
         "organ_name": "Reuter Opus 995", "year": "1952", "action": "Electro-pneumatic",
         "pedalboard": "AGO Pedalboard", "manuals": 3, "divisions": 4, "ranks": 44,
         "stoplist_url": None},
        {"institution": "Rhodes College", "room": "Organ Practice Room (Hassell)",
         "organ_name": "TBD", "year": None, "action": "Tracker",
         "pedalboard": "NON-AGO Pedalboard", "manuals": 2, "divisions": 2, "ranks": None,
         "stoplist_url": None},
        {"institution": "Rhodes College", "room": "Hardie Auditorium (Southwestern)",
         "organ_name": "TBD", "year": None, "action": "Tracker",
         "pedalboard": "AGO Pedalboard", "manuals": 2, "divisions": 3, "ranks": None,
         "stoplist_url": None},
        {"institution": "Idlewild Presbyterian", "room": "Sanctuary (Main)",
         "organ_name": "Bedient Opus 27", "year": "1989", "action": "Tracker",
         "pedalboard": "AGO Pedalboard", "manuals": 3, "divisions": 4, "ranks": 69,
         "stoplist_url": None},
        {"institution": "Idlewild Presbyterian", "room": "Trippeer Chapel (Main)",
         "organ_name": "Schantz Opus 104", "year": "1971", "action": "Electro-pneumatic",
         "pedalboard": "AGO Pedalboard", "manuals": 2, "divisions": 4, "ranks": 8,
         "stoplist_url": None},
        {"institution": "Grace-St. Luke's Episcopal", "room": "Sanctuary (Main)",
         "organ_name": "Schantz Opus 2175", "year": "2000", "action": "Electro-pneumatic",
         "pedalboard": "AGO Pedalboard", "manuals": 3, "divisions": 4, "ranks": 58,
         "stoplist_url": None},
        {"institution": "Germantown Presbyterian", "room": "Sanctuary (Main)",
         "organ_name": "Wicks Opus 6023", "year": None, "action": "Electro-pneumatic",
         "pedalboard": "AGO Pedalboard", "manuals": 2, "divisions": 3, "ranks": 17,
         "stoplist_url": None},
    ]

    building_ids = {}
    building_order = 0
    room_order_by_building = {}

    for o in organs:
        if o["institution"] not in building_ids:
            cur.execute(
                "INSERT INTO buildings (name, display_order) VALUES (?, ?)",
                (o["institution"], building_order)
            )
            building_ids[o["institution"]] = cur.lastrowid
            room_order_by_building[o["institution"]] = 0
            building_order += 1

        room_order = room_order_by_building[o["institution"]]
        room_order_by_building[o["institution"]] += 1

        cur.execute("""
            INSERT INTO rooms
                (name, building_id, display_order, is_available, organ_name, organ_year,
                 organ_action, organ_pedalboard, organ_manuals, organ_divisions, organ_ranks,
                 organ_stoplist_url, organ_description)
            VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            o["room"], building_ids[o["institution"]], room_order,
            o["organ_name"], o["year"], o["action"], o["pedalboard"],
            o["manuals"], o["divisions"], o["ranks"], o["stoplist_url"], None
        ))


def _seed_default_room_hours(cur):
    """Every room defaults to open 7:00am-10:00pm, every day of the week."""
    cur.execute("SELECT id FROM rooms")
    room_ids = [row[0] for row in cur.fetchall()]
    for room_id in room_ids:
        for weekday in range(7):
            cur.execute("""
                INSERT INTO room_hours (room_id, weekday, open_time, close_time)
                VALUES (?, ?, '07:00', '22:00')
            """, (room_id, weekday))


def _seed_sample_users(cur):
    """Sample accounts covering every role, for testing."""
    cur.execute("SELECT id, name FROM buildings")
    buildings = {row[1]: row[0] for row in cur.fetchall()}

    users = [
        ("Alice Student", "alice@school.edu", "password123", "student", None),
        ("Mr. Bach", "bach@school.edu", "password123", "faculty", None),
        ("Sam Safety", "safety@school.edu", "password123", "campus_safety", None),
        ("Admin User", "admin@school.edu", "password123", "admin", None),
        ("Pat Organist", "organist@idlewild.org", "password123", "parish_organist",
         buildings.get("Idlewild Presbyterian")),
    ]
    for name, email, password, role, building_id in users:
        cur.execute("""
            INSERT INTO users (name, email, password, role, building_id)
            VALUES (?, ?, ?, ?, ?)
        """, (name, email, password, role, building_id))


def get_rules(conn):
    """Fetch the single active rules row (creates a default if missing)."""
    row = conn.execute("SELECT * FROM reservation_rules ORDER BY id LIMIT 1").fetchone()
    if row is None:
        conn.execute("INSERT INTO reservation_rules (max_hours_per_day, max_advance_days) VALUES (3, 7)")
        conn.commit()
        row = conn.execute("SELECT * FROM reservation_rules ORDER BY id LIMIT 1").fetchone()
    return row


def buildings_in_order(conn, building_ids=None):
    """
    Returns buildings sorted by display_order (admin-controlled).
    If building_ids is given, only returns those (used for role scoping).
    """
    if building_ids is not None:
        if not building_ids:
            return []
        placeholders = ",".join("?" for _ in building_ids)
        return conn.execute(
            f"SELECT * FROM buildings WHERE id IN ({placeholders}) ORDER BY display_order, name",
            building_ids
        ).fetchall()
    return conn.execute("SELECT * FROM buildings ORDER BY display_order, name").fetchall()


def rooms_in_order(conn, building_ids=None):
    """
    Returns rooms (with building_name attached) sorted first by the
    building's display_order, then by the room's own display_order.
    If building_ids is given, only rooms in those buildings are returned
    (used for role scoping, e.g. a parish organist's own institution).
    """
    base_query = """
        SELECT rooms.*, buildings.name AS building_name,
               buildings.display_order AS building_display_order
        FROM rooms JOIN buildings ON rooms.building_id = buildings.id
    """
    if building_ids is not None:
        if not building_ids:
            return []
        placeholders = ",".join("?" for _ in building_ids)
        return conn.execute(
            base_query + f" WHERE rooms.building_id IN ({placeholders}) "
            "ORDER BY buildings.display_order, rooms.display_order, rooms.name",
            building_ids
        ).fetchall()
    return conn.execute(
        base_query + " ORDER BY buildings.display_order, rooms.display_order, rooms.name"
    ).fetchall()


def pending_recurring_groups(conn):
    """
    Returns one row per pending recurring series (grouped by recurrence_group),
    with the requester's name, the room, and how many occurrences are in the
    series. Used by the faculty/admin approval screen.
    """
    return conn.execute("""
        SELECT
            reservations.recurrence_group,
            MIN(reservations.start_time) AS first_start,
            MAX(reservations.end_time) AS last_end,
            COUNT(*) AS occurrence_count,
            reservations.room_id,
            rooms.name AS room_name,
            buildings.name AS building_name,
            reservations.user_id,
            users.name AS user_name
        FROM reservations
        JOIN rooms ON reservations.room_id = rooms.id
        JOIN buildings ON rooms.building_id = buildings.id
        JOIN users ON reservations.user_id = users.id
        WHERE reservations.approval_status = 'pending'
        GROUP BY reservations.recurrence_group
        ORDER BY first_start
    """).fetchall()


WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def get_room_hours(conn, room_id):
    """Returns all 7 weekday rows for a room's hours, ordered Monday-Sunday."""
    return conn.execute(
        "SELECT * FROM room_hours WHERE room_id = ? ORDER BY weekday", (room_id,)
    ).fetchall()


def get_room_hours_for_weekday(conn, room_id, weekday):
    """Returns the single room_hours row for one room/weekday, or None."""
    return conn.execute(
        "SELECT * FROM room_hours WHERE room_id = ? AND weekday = ?", (room_id, weekday)
    ).fetchone()


def set_room_hours(conn, room_id, weekday, open_time, close_time):
    """
    Upserts the hours for one room/weekday. open_time/close_time can be
    None to mean "closed all day."
    """
    existing = get_room_hours_for_weekday(conn, room_id, weekday)
    if existing:
        conn.execute(
            "UPDATE room_hours SET open_time = ?, close_time = ? WHERE id = ?",
            (open_time, close_time, existing["id"])
        )
    else:
        conn.execute(
            "INSERT INTO room_hours (room_id, weekday, open_time, close_time) VALUES (?, ?, ?, ?)",
            (room_id, weekday, open_time, close_time)
        )
