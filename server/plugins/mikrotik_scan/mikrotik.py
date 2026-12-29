#!/usr/bin/env python

import os
import ssl
import sys

# Register NetAlertX directories
INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from plugin_helper import Plugin_Objects, normalize_mac  # noqa: E402 [flake8 lint suppression]
from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value  # noqa: E402 [flake8 lint suppression]
from const import logPath  # noqa: E402 [flake8 lint suppression]
import conf  # noqa: E402 [flake8 lint suppression]
from pytz import timezone  # noqa: E402 [flake8 lint suppression]
from librouteros import connect  # noqa: E402 [flake8 lint suppression]
from librouteros.exceptions import TrapError  # noqa: E402 [flake8 lint suppression]

# Make sure the TIMEZONE for logging is correct
conf.tz = timezone(get_setting_value('TIMEZONE'))

# Make sure log level is initialized correctly
Logger(get_setting_value('LOG_LEVEL'))

pluginName = 'MTSCAN'

LOG_PATH = logPath + '/plugins'
LOG_FILE = os.path.join(LOG_PATH, f'script.{pluginName}.log')
RESULT_FILE = os.path.join(LOG_PATH, f'last_result.{pluginName}.log')


def main():

    mylog('verbose', [f'[{pluginName}] In script'])

    # init global variables
    global MT_HOST, MT_PORT, MT_USER, MT_PASS, MT_USE_SSL

    # Initialize the Plugin obj output file
    plugin_objects = Plugin_Objects(RESULT_FILE)

    # Mikrotik settings
    MT_HOST = get_setting_value('MTSCAN_MT_HOST')
    MT_PORT = get_setting_value('MTSCAN_MT_PORT')
    MT_USER = get_setting_value('MTSCAN_MT_USER')
    MT_PASS = get_setting_value('MTSCAN_MT_PASS')
    MT_USE_SSL = get_setting_value('MTSCAN_MT_USE_SSL')

    plugin_objects = get_entries(plugin_objects)

    plugin_objects.write_result_file()

    mylog('verbose', [f'[{pluginName}] Scan finished, found {len(plugin_objects)} devices'])


def get_entries(plugin_objects: Plugin_Objects) -> Plugin_Objects:

    try:
        # connect router; api-ssl (TLS, port 8729) uses a self-signed
        # certificate on the router, so certificate verification is disabled.
        # ssl_wrapper is only passed when TLS is enabled: librouteros 3.x
        # calls kwargs["ssl_wrapper"](sock) unconditionally, so an explicit
        # None would break the plaintext path on older installs.
        connect_kwargs = {}
        if str(MT_USE_SSL).lower() in ("true", "1"):
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            connect_kwargs["ssl_wrapper"] = context.wrap_socket
        api = connect(username=MT_USER, password=MT_PASS, host=MT_HOST, port=MT_PORT, **connect_kwargs)

        # get dhcp leases
        leases = api('/ip/dhcp-server/lease/print')

        for lease in leases:
            lease_id = lease.get('.id')
            address = lease.get('address')
            raw_mac_address = lease.get('mac-address')
            host_name = lease.get('host-name')
            comment = lease.get('comment')
            last_seen = lease.get('last-seen')
            status = lease.get('status')
            device_name = comment or host_name or "(unknown)"

            mylog('verbose', f"ID: {lease_id}, Address: {address}, MAC: {raw_mac_address}, Host Name: {host_name}, Comment: {comment}, Last Seen: {last_seen}, Status: {status}")

            if status == "bound" and raw_mac_address:
                mac_address = normalize_mac(raw_mac_address)
                plugin_objects.add_object(
                    primaryId   = mac_address,
                    secondaryId = address,
                    watched1    = address,
                    watched2    = device_name,
                    watched3    = host_name,
                    watched4    = last_seen,
                    extra       = '',
                    helpVal1    = comment,
                    foreignKey  = mac_address)

    except TrapError as e:
        mylog('error', [f"An error occurred: {e}"])
    except Exception as e:
        mylog('error', [f"Failed to connect to MikroTik API: {e}"])

    mylog('verbose', [f'[{pluginName}] Script finished'])

    return plugin_objects


# ===============================================================================
# BEGIN
# ===============================================================================
if __name__ == '__main__':
    main()
