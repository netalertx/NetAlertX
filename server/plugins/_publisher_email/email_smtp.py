#!/usr/bin/env python
import os
import sys
import re
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from email.header import Header
from email.utils import parseaddr
from email.utils import formatdate
from uuid import uuid4
import smtplib
import socket
import ssl

# Register NetAlertX directories
INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

# NetAlertX modules
import conf  # noqa: E402 [flake8 lint suppression]
from const import confFileName, logPath  # noqa: E402 [flake8 lint suppression]
from plugin_helper import Plugin_Objects  # noqa: E402 [flake8 lint suppression]
from utils.datetime_utils import timeNowUTC  # noqa: E402 [flake8 lint suppression]
from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value, hide_email  # noqa: E402 [flake8 lint suppression]
from models.notification_instance import NotificationInstance  # noqa: E402 [flake8 lint suppression]
from database import DB  # noqa: E402 [flake8 lint suppression]
from pytz import timezone  # noqa: E402 [flake8 lint suppression]

# Make sure the TIMEZONE for logging is correct
conf.tz = timezone(get_setting_value('TIMEZONE'))

# Make sure log level is initialized correctly
Logger(get_setting_value('LOG_LEVEL'))

pluginName = 'SMTP'

LOG_PATH = logPath + '/plugins'
RESULT_FILE = os.path.join(LOG_PATH, f'last_result.{pluginName}.log')


def main():
    """Send every notification this publisher hasn't already processed,
    and record each attempt via markPublished() regardless of send()
    outcome."""

    mylog('verbose', [f'[{pluginName}](publisher) In script'])

    # Check if basic config settings supplied
    if check_config() is False:
        mylog('none', [f'[{pluginName}] ⚠ ERROR: Publisher notification gateway not set up correctly. Check your {confFileName} {pluginName}_* variables.'])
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

    # mylog('verbose', [f'[{pluginName}] new_notifications: ', new_notifications])
    mylog('verbose', [f'[{pluginName}] SMTP_SERVER: ', get_setting_value("SMTP_SERVER")])
    mylog('verbose', [f'[{pluginName}] SMTP_PORT: ', get_setting_value("SMTP_PORT")])
    mylog('verbose', [f'[{pluginName}] SMTP_SKIP_LOGIN: ', get_setting_value("SMTP_SKIP_LOGIN")])
    # mylog('verbose', [f'[{pluginName}] SMTP_USER: ', get_setting_value("SMTP_USER")])
    # mylog('verbose', [f'[{pluginName}] SMTP_PASS: ', get_setting_value("SMTP_PASS")])
    mylog('verbose', [f'[{pluginName}] SMTP_SKIP_TLS: ', get_setting_value("SMTP_SKIP_TLS")])
    mylog('verbose', [f'[{pluginName}] SMTP_FORCE_SSL: ', get_setting_value("SMTP_FORCE_SSL")])
    # mylog('verbose', [f'[{pluginName}] SMTP_REPORT_TO: ', get_setting_value("SMTP_REPORT_TO")])
    # mylog('verbose', [f'[{pluginName}] SMTP_REPORT_FROM: ', get_setting_value("SMTP_REPORT_FROM")])

    # Process the new notifications (see the Notifications DB table for structure or check the /php/server/query_json.php?file=table_notifications.json endpoint)
    for notification in new_notifications:

        # Send notification
        result = send(notification["HTML"], notification["Text"])

        # Log result
        plugin_objects.add_object(
            primaryId   = pluginName,
            secondaryId = timeNowUTC(),
            watched1    = notification["GUID"],
            watched2    = result,
            watched3    = 'null',
            watched4    = 'null',
            extra       = 'null',
            foreignKey  = notification["GUID"]
        )

        # Record this attempt so a crash before the end-of-cycle status
        # flip can't cause this notification to be resent to this publisher.
        notifications.markPublished(notification["GUID"], pluginName)

    plugin_objects.write_result_file()


# -------------------------------------------------------------------------------
def check_config():

    server      = get_setting_value('SMTP_SERVER')
    report_to   = get_setting_value("SMTP_REPORT_TO")
    report_from = get_setting_value("SMTP_REPORT_FROM")

    if server == '' or report_from == '' or report_to == '':
        mylog('none', [f'[Email Check Config] ⚠ ERROR: Email service not set up correctly. Check your {confFileName} SMTP_*, SMTP_REPORT_FROM and SMTP_REPORT_TO variables.'])
        return False
    else:
        return True


# -------------------------------------------------------------------------------
def attach_report_body(msg, message_html, message_text):
    """Embed the bundled logo for SMTP without loading remote content."""
    msg.attach(MIMEText(message_text, 'plain'))
    logo_url = "https://netalertx.com/NetAlertX_logo.png"
    if logo_url not in message_html:
        msg.attach(MIMEText(message_html, 'html'))
        return

    try:
        with open(os.path.join(INSTALL_PATH, "front", "img", "NetAlertX_logo.png"), "rb") as logo:
            image = MIMEImage(logo.read(), _subtype="png")
    except OSError:
        # Keep notifications working, without a remote image fallback.
        mylog('none', '[SMTP] Bundled logo unavailable; sending without logo.')
        logo_tag = (r"""<img\b[^>]*\s+src\s*=\s*(["']?)"""
                    + re.escape(logo_url) + r"\1(?=[\s/>])[^>]*>")
        message_html = re.sub(logo_tag, "", message_html, flags=re.IGNORECASE).replace(logo_url, "")
        msg.attach(MIMEText(message_html, 'html'))
        return

    cid = f"<{uuid4().hex}@netalertx.invalid>"
    image.add_header("Content-ID", cid)
    image.add_header("Content-Disposition", "inline", filename="NetAlertX_logo.png")
    related = MIMEMultipart("related", type="text/html")
    related.attach(MIMEText(message_html.replace(logo_url, "cid:" + cid[1:-1]), 'html'))
    related.attach(image)
    msg.attach(related)


def send(pHTML, pText):

    mylog('debug', [f'[{pluginName}] SMTP_REPORT_TO: {hide_email(str(get_setting_value("SMTP_REPORT_TO")))} SMTP_USER: {hide_email(str(get_setting_value("SMTP_USER")))}'])

    to_emails = []

    # handle multiple emails
    if ',' in get_setting_value("SMTP_REPORT_TO"):
        to_emails = get_setting_value("SMTP_REPORT_TO").split(',')
    else:
        to_emails.append(get_setting_value("SMTP_REPORT_TO"))

    # remove empty array and whitespace only entries
    to_emails = [x for x in to_emails if x and x.strip()]

    # throw error if array empty
    if not to_emails:
        mylog('none', [f'[Email Check Config] ⚠ ERROR: Email service not set up correctly. Check your {confFileName} SMTP_REPORT_TO variable.'])
        return False

    subject, from_email, emails, message_html, message_text = sanitize_email_content(
        str(get_setting_value("SMTP_SUBJECT")),
        get_setting_value("SMTP_REPORT_FROM"),
        to_emails,
        pHTML,
        pText
    )

    mylog('debug', [f'[{pluginName}] Sending emails to {emails}'])

    for mail_addr in emails:

        mail_addr = mail_addr.strip()

        # Compose email
        msg             = MIMEMultipart('alternative')
        msg['Subject']  = subject
        msg['From']     = from_email
        msg['To']       = mail_addr
        msg['Date']     = formatdate(localtime=True)

        attach_report_body(msg, message_html, message_text)

        # Set a timeout for the SMTP connection (in seconds)
        smtp_timeout = 30

        mylog('debug', ['Trying to open connection to ' + str(get_setting_value('SMTP_SERVER')) + ':' + str(get_setting_value('SMTP_PORT'))])

        if get_setting_value("LOG_LEVEL") == 'debug':

            send_email(msg, smtp_timeout)

        else:

            try:
                send_email(msg, smtp_timeout)

            except smtplib.SMTPAuthenticationError as e:
                mylog('none', ['      ERROR: Couldn\'t connect to the SMTP server (SMTPAuthenticationError)'])
                mylog('none', ['      ERROR: Double-check your SMTP_USER and SMTP_PASS settings.)'])
                mylog('none', ['      ERROR: ', str(e)])
            except smtplib.SMTPServerDisconnected as e:
                mylog('none', ['      ERROR: Couldn\'t connect to the SMTP server (SMTPServerDisconnected)'])
                mylog('none', ['      ERROR: ', str(e)])
            except socket.gaierror as e:
                mylog('none', ['      ERROR: Could not resolve hostname (socket.gaierror)'])
                mylog('none', ['      ERROR: ', str(e)])
            except ssl.SSLError as e:
                mylog('none', ['      ERROR: Could not establish SSL connection (ssl.SSLError)'])
                mylog('none', ['      ERROR: Are you sure you need SMTP_FORCE_SSL enabled? Check your SMTP provider docs.'])
                mylog('none', ['      ERROR: ', str(e)])


# ----------------------------------------------------------------------------------
def send_email(msg, smtp_timeout):
    # Send mail
    if get_setting_value('SMTP_FORCE_SSL'):
        mylog('debug', ['SMTP_FORCE_SSL == True so using .SMTP_SSL()'])
        if get_setting_value("SMTP_PORT") == 0:
            mylog('debug', ['SMTP_PORT == 0 so sending .SMTP_SSL(SMTP_SERVER)'])
            smtp_connection = smtplib.SMTP_SSL(get_setting_value('SMTP_SERVER'))
        else:
            mylog('debug', ['SMTP_PORT == 0 so sending .SMTP_SSL(SMTP_SERVER, SMTP_PORT)'])
            smtp_connection = smtplib.SMTP_SSL(get_setting_value('SMTP_SERVER'), get_setting_value('SMTP_PORT'), timeout=smtp_timeout)

    else:
        mylog('debug', ['SMTP_FORCE_SSL == False so using .SMTP()'])
        if get_setting_value("SMTP_PORT") == 0:
            mylog('debug', ['SMTP_PORT == 0 so sending .SMTP(SMTP_SERVER)'])
            smtp_connection = smtplib.SMTP(get_setting_value('SMTP_SERVER'))
        else:
            mylog('debug', ['SMTP_PORT == 0 so sending .SMTP(SMTP_SERVER, SMTP_PORT)'])
            smtp_connection = smtplib.SMTP(get_setting_value('SMTP_SERVER'), get_setting_value('SMTP_PORT'))

    mylog('debug', ['Setting SMTP debug level'])

    # Log level set to debug of the communication between SMTP server and client
    if get_setting_value('LOG_LEVEL') == 'debug':
        smtp_connection.set_debuglevel(1)

    mylog('debug', ['Sending .ehlo()'])
    smtp_connection.ehlo()

    if not get_setting_value('SMTP_SKIP_TLS'):
        mylog('debug', ['SMTP_SKIP_TLS == False so sending .starttls()'])
        smtp_connection.starttls()
        mylog('debug', ['SMTP_SKIP_TLS == False so sending .ehlo()'])
        smtp_connection.ehlo()
    if not get_setting_value('SMTP_SKIP_LOGIN'):
        mylog('debug', ['SMTP_SKIP_LOGIN == False so sending .login()'])
        smtp_connection.login(get_setting_value('SMTP_USER'), get_setting_value('SMTP_PASS'))

    mylog('debug', ['Sending .sendmail()'])
    smtp_connection.sendmail(get_setting_value("SMTP_REPORT_FROM"), msg['To'], msg.as_string())
    smtp_connection.quit()


# ----------------------------------------------------------------------------------
def sanitize_email_content(subject, from_email, to_emails, message_html, message_text):
    # Validate and sanitize subject
    subject = Header(subject, 'utf-8').encode()

    # Validate and sanitize sender's email address
    from_name, from_address = parseaddr(from_email)
    from_email = Header(from_name, 'utf-8').encode() + ' <' + from_address + '>'

    emails = []
    for to_email in to_emails:
        # Validate and sanitize recipient's email address
        to_name, to_address = parseaddr(to_email)
        emails.append(Header(to_name, 'utf-8').encode() + ' <' + to_address + '>')

    # Validate and sanitize message content
    # Remove potentially problematic characters
    message_html = re.sub(r'[^\x00-\x7F]+', ' ', message_html)
    message_text = re.sub(r'[^\x00-\x7F]+', ' ', message_text)

    return subject, from_email, emails, message_html, message_text


# ----------------------------------------------------------------------------------
if __name__ == '__main__':
    sys.exit(main())
