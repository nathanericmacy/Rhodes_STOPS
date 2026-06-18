"""
permissions.py — All role-based rules in one place.

Each function answers one yes/no question about what a role is allowed
to do. Routes in app.py call these instead of checking roles inline,
so if a rule ever changes, you only change it here.
"""


def can_book(role):
    """Who can make a reservation at all."""
    return role in ("student", "faculty", "parish_organist", "admin")


def can_override(role):
    """Who can override an existing reservation (book over a conflict)."""
    return role in ("faculty", "admin")


def can_delete_any_reservation(role):
    """
    Who can delete ANY reservation outright (not just their own) —
    including a single occurrence inside someone else's recurring series.
    """
    return role in ("faculty", "campus_safety", "parish_organist", "admin")


def can_block_time(role):
    """Who can block time for lessons/recitals."""
    return role in ("faculty", "admin")


def can_mark_maintenance(role):
    """Who can mark a room unavailable."""
    return role in ("campus_safety", "parish_organist", "admin")


def can_view_all_schedules(role):
    """Who can see everyone's reservations, not just their own."""
    return role in ("faculty", "campus_safety", "parish_organist", "admin")


def can_create_recurring(role):
    """
    Everyone who can book can also request a recurring series.
    Whether it needs approval first is decided separately,
    see needs_recurring_approval() below.
    """
    return can_book(role)


def needs_recurring_approval(role):
    """Student-created recurring series must be approved before they count."""
    return role == "student"


def can_approve_recurring(role):
    """Who can approve or deny a pending recurring request."""
    return role in ("faculty", "admin")


def can_run_reports(role):
    """Who can run organ/building reports."""
    return role in ("parish_organist", "admin")


def can_manage_users(role):
    """Who can view/change other users' roles, or remove a user."""
    return role == "admin"


def can_manage_rooms(role):
    """Who can add/edit rooms and organ info, or reorder them."""
    return role == "admin"


def can_set_room_hours(role):
    """
    Who can set an organ's weekly availability hours. Admin can do this
    for any room; parish organist can only do it for their own
    institution's rooms (enforced separately via is_scoped_to_building).
    """
    return role in ("admin", "parish_organist")


def can_view_data_dashboard(role):
    """Who can see the analytics/Data dashboard."""
    return role in ("faculty", "admin")


def can_set_rules(role):
    """Who can change the student hour/day limits."""
    return role == "admin"


def is_admin(role):
    return role == "admin"


def is_scoped_to_building(role, user_building_id, target_building_id):
    """
    Parish organists can only act on rooms in their own building.
    Everyone else (who has permission at all) is unrestricted.
    """
    if role == "parish_organist":
        return user_building_id == target_building_id
    return True
