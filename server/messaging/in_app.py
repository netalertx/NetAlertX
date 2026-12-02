import os
import sys
import json
import uuid
import fcntl

from flask import jsonify

# Register NetAlertX directories
INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server"])

from const import apiPath  # noqa: E402 [flake8 lint suppression]
from logger import mylog  # noqa: E402 [flake8 lint suppression]
from utils.datetime_utils import timeNowUTC  # noqa: E402 [flake8 lint suppression]
from api_server.sse_broadcast import broadcast_unread_notifications_count  # noqa: E402 [flake8 lint suppression]


NOTIFICATION_API_FILE = apiPath + 'user_notifications.json'


def locked_notifications_file(callback):
    """Run callback(data) under an exclusive lock on the notifications file,
    then persist whatever in-place mutation callback made back to disk.

    This is the only safe way to read-modify-write
    NOTIFICATION_API_FILE - every other function in this module that touches
    the file (read-only or read-modify-write) must go through this or
    read_notifications_file() below, never open() it directly. A direct
    open() races against this function's seek(0)+truncate()+dump(): a
    reader can observe a momentarily-empty file (a bare open("w") truncates
    before any content is written) or a half-written one, surfacing as
    json.JSONDecodeError with wildly different messages ("Expecting value:
    line 1 column 1" for the empty case, a mid-structure error at some large
    byte offset for the half-written case) depending on exactly when the
    race lands.
    """
    # Ensure file exists
    if not os.path.exists(NOTIFICATION_API_FILE):
        with open(NOTIFICATION_API_FILE, "w") as f:
            f.write("[]")

    with open(NOTIFICATION_API_FILE, "r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            raw = f.read().strip() or "[]"
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                mylog("none", "[Notification] Corrupted JSON detected, resetting.")
                data = []

            # Let caller modify data
            result = callback(data)

            # Write back atomically
            f.seek(0)
            f.truncate()
            json.dump(data, f, indent=4)
            # flock is purely advisory and has no relation to Python's own
            # write buffering - a concurrent locker that acquires the lock
            # right after LOCK_UN below would otherwise be free to read
            # before this write has actually reached the OS, seeing a
            # truncated file even though the lock was held the whole time.
            f.flush()

            return result
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def read_notifications_file():
    """Read-only, lock-protected access to the notifications file.

    Takes a shared lock, so concurrent reads don't block each other, but
    still excludes locked_notifications_file()'s exclusive write lock - see
    its docstring for why a plain open() here would be unsafe. Returns an
    empty list for a missing or corrupt file rather than raising, matching
    locked_notifications_file()'s own reset-on-corruption behavior.
    """
    if not os.path.exists(NOTIFICATION_API_FILE):
        return []

    with open(NOTIFICATION_API_FILE, "r") as f:
        fcntl.flock(f, fcntl.LOCK_SH)
        try:
            raw = f.read().strip() or "[]"
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                mylog("none", "[Notification] Corrupted JSON detected while reading.")
                return []
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


# Show Frontend User Notification
def write_notification(content, level="alert", timestamp=None):
    """
    Create and append a new user notification entry to the notifications file.

    Args:
        content (str): The message content to display to the user.
        level (str, optional): Notification severity (e.g., 'info', 'alert', 'warning').
                               Defaults to 'alert'.
        timestamp (datetime, optional): Custom timestamp; if None, uses current time.

    Returns:
        None
    """
    if timestamp is None:
        timestamp = timeNowUTC()

    notification = {
        "timestamp": str(timestamp),
        "guid": str(uuid.uuid4()),
        "read": 0,
        "level": level,
        "content": content,
    }

    def update(notifications):
        notifications.append(notification)

    locked_notifications_file(update)

    try:
        unread_count = sum(1 for n in read_notifications_file() if n.get("read", 0) == 0)
        broadcast_unread_notifications_count(unread_count)
    except Exception as e:
        mylog("none", [f"[Notification] Failed to broadcast unread count: {e}"])


# Trim notifications
def remove_old(keepNumberOfEntries):
    """
    Trim the notifications file, keeping only the most recent N entries.

    Args:
        keepNumberOfEntries (int): Number of latest notifications to retain.

    Returns:
        None
    """
    # Check if file exists
    if not os.path.exists(NOTIFICATION_API_FILE):
        mylog("info", "[Notification] No notifications file to clean.")
        return

    def trim(notifications):
        if not isinstance(notifications, list):
            mylog("none", "[Notification] Invalid format: not a list")
            return
        try:
            notifications.sort(key=lambda x: x["timestamp"], reverse=True)
        except KeyError:
            mylog("none", "[Notification] Missing timestamp in one or more entries")
            return
        del notifications[keepNumberOfEntries:]

    try:
        locked_notifications_file(trim)
    except OSError as e:
        mylog("none", f"[Notification] Error reading/writing notifications file: {e}")
        return

    mylog("verbose", f"[Notification] Trimmed notifications to latest {keepNumberOfEntries}")


def mark_all_notifications_read():
    """
    Mark all existing notifications as read.

    Returns:
        dict: JSON-compatible dictionary containing:
            {
                "success": bool,
                "error": str (optional)
            }
    """
    # If notifications file does not exist, nothing to mark
    if not os.path.exists(NOTIFICATION_API_FILE):
        return {"success": True}

    def mark_all_read(notifications):
        for n in notifications:
            n["read"] = 1

    try:
        locked_notifications_file(mark_all_read)
    except OSError as e:
        mylog("none", f"[Notification] Failed to read/write notifications: {e}")
        return {"success": False, "error": str(e)}

    mylog("debug", "[Notification] All notifications marked as read.")

    # Broadcast unread count update
    try:
        broadcast_unread_notifications_count(0)
    except Exception as e:
        mylog("none", [f"[Notification] Failed to broadcast unread count: {e}"])

    return {"success": True}


def delete_notifications():
    """
    Delete all notifications from the JSON file.

    Returns:
        A JSON response with {"success": True}.
    """
    locked_notifications_file(lambda notifications: notifications.clear())
    mylog("debug", "[Notification] All notifications deleted.")

    # Broadcast unread count update
    try:
        broadcast_unread_notifications_count(0)
    except Exception as e:
        mylog("none", [f"[Notification] Failed to broadcast unread count: {e}"])

    return jsonify({"success": True})


def get_unread_notifications():
    """
    Retrieve all unread notifications from the JSON file.

    Returns:
        A JSON array of unread notification objects.
    """
    notifications = read_notifications_file()
    unread = [n for n in notifications if n.get("read", 0) == 0]
    return unread


def mark_notification_as_read(guid=None):
    """
    Mark a notification as read based on GUID.
    If guid is None, mark all notifications as read.

    Args:
        guid (str, optional): The GUID of the notification to mark. Defaults to None.

    Returns:
        dict: {"success": True} on success, {"success": False, "error": "..."} on failure
    """
    if not os.path.exists(NOTIFICATION_API_FILE):
        return {"success": True}

    def mark_read(notifications):
        for notification in notifications:
            if guid is None or notification.get("guid") == guid:
                notification["read"] = 1
        return notifications

    try:
        notifications = locked_notifications_file(mark_read)
    except OSError as e:
        error_msg = f"Failed to read/write notification file: {e}"
        mylog("none", f"[Notification] {error_msg}")
        return {"success": False, "error": error_msg}

    try:
        unread_count = sum(1 for n in notifications if n.get("read", 0) == 0)
        broadcast_unread_notifications_count(unread_count)
    except Exception as e:
        mylog("none", [f"[Notification] Failed to broadcast unread count: {e}"])

    return {"success": True}


def update_unread_notifications_count():
    """
    Re-broadcast unread notifications for the frontend .
    """
    broadcast_unread_notifications_count(len(get_unread_notifications()))


def delete_notification(guid):
    """
    Delete a notification from the notifications file based on its GUID.

    Args:
        guid (str): The GUID of the notification to delete.

    Returns:
        dict: {"success": True} on success, {"success": False, "error": "..."} on failure
    """
    if not guid:
        return {"success": False, "error": "GUID is required"}

    if not os.path.exists(NOTIFICATION_API_FILE):
        return {"success": True}  # Nothing to delete

    def remove_guid(notifications):
        notifications[:] = [n for n in notifications if n.get("guid") != guid]
        return notifications

    try:
        filtered_notifications = locked_notifications_file(remove_guid)
    except OSError as e:
        mylog("none", f"[Notification] Failed to delete notification {guid}: {e}")
        return {"success": False, "error": str(e)}

    # Broadcast unread count update
    try:
        unread_count = sum(1 for n in filtered_notifications if n.get("read", 0) == 0)
        broadcast_unread_notifications_count(unread_count)
    except Exception as e:
        mylog("none", [f"[Notification] Failed to broadcast unread count: {e}"])

    return {"success": True}
