#!/usr/bin/env python

import subprocess
import os
import sys
import json

# Register NetAlertX directories
INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

import conf  # noqa: E402 [flake8 lint suppression]
from const import confFileName, logPath  # noqa: E402 [flake8 lint suppression]
from plugin_helper import Plugin_Objects, per_item_timeout  # noqa: E402 [flake8 lint suppression]
from utils.datetime_utils import timeNowUTC  # noqa: E402 [flake8 lint suppression]
from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value  # noqa: E402 [flake8 lint suppression]
from models.notification_instance import NotificationInstance  # noqa: E402 [flake8 lint suppression]
from database import DB  # noqa: E402 [flake8 lint suppression]
from pytz import timezone  # noqa: E402 [flake8 lint suppression]

# Make sure the TIMEZONE for logging is correct
conf.tz = timezone(get_setting_value('TIMEZONE'))

# Make sure log level is initialized correctly
Logger(get_setting_value('LOG_LEVEL'))

pluginName = 'TELEGRAM'

LOG_PATH = logPath + '/plugins'
RESULT_FILE = os.path.join(LOG_PATH, f'last_result.{pluginName}.log')


def main():
    """Send every notification this publisher hasn't already processed,
    dividing the run's timeout budget across the queue, and record each
    attempt via markPublished() regardless of send() outcome."""
    mylog('verbose', [f'[{pluginName}](publisher) In script'])

    # Check if basic config settings supplied
    if check_config() is False:
        mylog('none', [
            f'[{pluginName}] ⚠ ERROR: Publisher notification gateway not set up correctly. Check your {confFileName} {pluginName}_* variables.'])
        return

    # Create a database connection
    db = DB()  # instance of class DB
    db.open()

    # Initialize the Plugin obj output file
    plugin_objects = Plugin_Objects(RESULT_FILE)

    # Create a NotificationInstance instance
    notifications = NotificationInstance(db)

    # Retrieve new notifications this publisher hasn't already processed
    new_notifications = notifications.getNew(pluginName)

    # RUN_TIMEOUT is enforced by the core plugin runner as this whole
    # script's kill-timeout, not a safe per-request timeout - divide it
    # across the queue so a burst of notifications can't let one slow send()
    # call consume the whole budget and get the process killed mid-loop.
    run_timeout = int(get_setting_value('TELEGRAM_RUN_TIMEOUT'))
    per_call_timeout = per_item_timeout(run_timeout, len(new_notifications))

    # Process the new notifications (see the Notifications DB table for structure or check the /php/server/query_json.php?file=table_notifications.json endpoint)
    for notification in new_notifications:
        # Send notification
        result = send(notification["Text"], per_call_timeout)

        # Log result
        plugin_objects.add_object(
            primaryId=pluginName,
            secondaryId=timeNowUTC(),
            watched1=notification["GUID"],
            watched2=result,
            watched3='null',
            watched4='null',
            extra='null',
            foreignKey=notification["GUID"]
        )

        # Record this attempt so a crash before the end-of-cycle status
        # flip can't cause this notification to be resent to this publisher.
        notifications.markPublished(notification["GUID"], pluginName)

    plugin_objects.write_result_file()


# -------------------------------------------------------------------------------
def check_config():
    return True


# -------------------------------------------------------------------------------
def send(text, timeout=None):
    """
    Send a Telegram notification.
    """
    limit = get_setting_value('TELEGRAM_SIZE')
    if timeout is None:
        timeout = int(get_setting_value('TELEGRAM_RUN_TIMEOUT'))
    curl_timeout = str(max(1, timeout - 1))

    # Ensure the final payload, including the truncation marker,
    # never exceeds TELEGRAM_SIZE.
    truncation_marker = " (text was truncated)"
    if len(text) > limit:
        payload_data = (text[:max(0, limit - len(truncation_marker))] + truncation_marker)[:limit]
    else:
        payload_data = text

    payload = json.dumps({
        "chat_id": get_setting_value('TELEGRAM_HOST'),
        "text": payload_data,
        "disable_notification": False
    })

    cmd = [
        "curl",
        "--location",

        # Prevent curl from hanging indefinitely.
        # Both values are intentionally below RUN_TIMEOUT.
        "--connect-timeout", curl_timeout,
        "--max-time", curl_timeout,

        f"https://api.telegram.org/bot{get_setting_value('TELEGRAM_URL')}/sendMessage",
        "--header",
        "Content-Type: application/json",
        "--data",
        payload,
    ]

    mylog("debug", ["Executing: Telegram sendMessage", "--data <json>"])

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )

        mylog("debug", [proc.stdout])

        # curl execution failed
        if proc.returncode != 0:
            raise subprocess.CalledProcessError(
                proc.returncode,
                cmd,
                output=proc.stdout,
            )

        # Telegram API returned an error
        try:
            response = json.loads(proc.stdout)
            if isinstance(response, dict) and response.get("ok") is False:
                raise RuntimeError(proc.stdout)
        except json.JSONDecodeError:
            # Ignore non-JSON responses and preserve existing behavior.
            pass

        return proc.stdout

    except OSError:
        # Propagate filesystem/process execution errors.
        raise


if __name__ == '__main__':
    sys.exit(main())
