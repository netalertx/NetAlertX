"""
Unit tests for get_sessions_calendar() (server/api_server/sessions_endpoint.py).

The Presence calendar asks for the sessions of one visible range (a day, a
week, a month, ...). Every session overlapping that range must be returned,
including one that connected before the range and disconnected after it.
"""

import os
import sys
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from flask import Flask

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db_test_helpers import insert_session, make_db  # noqa: E402

INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server"])

from api_server.sessions_endpoint import get_sessions_calendar  # noqa: E402

MAC = "aa:bb:cc:dd:ee:01"
OTHER_MAC = "aa:bb:cc:dd:ee:02"
RANGE_START = "2026-03-09"
RANGE_END = "2026-03-16"


def _calendar(conn, mac=None):
    """Return the calendar events for the test range."""
    with patch("api_server.sessions_endpoint.get_temp_db_connection", return_value=conn):
        with Flask(__name__).app_context():
            return get_sessions_calendar(RANGE_START, RANGE_END, mac).get_json()["sessions"]


def _utc(event_time):
    """Return an event time in UTC: events use the TIMEZONE the app is set to."""
    return datetime.fromisoformat(event_time).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def test_session_spanning_the_whole_range_is_returned():
    """Online from before the visible week until after it: present all week."""
    conn = make_db()
    insert_session(conn, MAC, "2026-03-05 10:00:00", "2026-03-20 18:30:00")

    sessions = _calendar(conn)

    assert [s["resourceId"] for s in sessions] == [MAC]
    assert _utc(sessions[0]["start"]) == "2026-03-05 10:00:00"
    assert _utc(sessions[0]["end"]) == "2026-03-20 18:30:00"


def test_spanning_session_respects_the_mac_filter():
    """The device details tab receives its own device's session and no other."""
    conn = make_db()
    insert_session(conn, MAC, "2026-03-05 10:00:00", "2026-03-20 18:30:00")
    insert_session(conn, OTHER_MAC, "2026-03-04 10:00:00", "2026-03-21 18:30:00")

    sessions = _calendar(conn, mac=MAC)

    assert [s["resourceId"] for s in sessions] == [MAC]
    assert _utc(sessions[0]["start"]) == "2026-03-05 10:00:00"
    assert _utc(sessions[0]["end"]) == "2026-03-20 18:30:00"


@pytest.mark.parametrize(
    "connected, disconnected, still_connected, expected",
    [
        ("2026-03-10 08:00:00", "2026-03-11 09:00:00", 0, 1),  # inside the range
        ("2026-03-05 10:00:00", "2026-03-10 09:00:00", 0, 1),  # ends inside
        ("2026-03-14 10:00:00", "2026-03-20 09:00:00", 0, 1),  # starts inside
        ("2026-03-05 10:00:00", None, 1, 1),                   # still connected
        ("2026-03-01 10:00:00", "2026-03-05 09:00:00", 0, 0),  # entirely before
        ("2026-03-17 10:00:00", "2026-03-20 09:00:00", 0, 0),  # entirely after
        ("2026-03-05 10:00:00", None, 0, 0),                   # disconnection never recorded
        (None, "2026-03-20 09:00:00", 0, 0),                   # connection never recorded
    ],
)
def test_other_sessions_are_selected_as_before(connected, disconnected, still_connected, expected):
    """Every other position relative to the range keeps its current result."""
    conn = make_db()
    insert_session(conn, MAC, connected, disconnected, still_connected=still_connected)

    assert len(_calendar(conn)) == expected


def test_open_session_is_drawn_as_still_connected():
    """Green marks a device that is online now; orange marks a missing event."""
    conn = make_db()
    insert_session(conn, MAC, "2026-03-05 10:00:00", None, still_connected=1)

    assert [s["color"] for s in _calendar(conn)] == ["#00a659"]
