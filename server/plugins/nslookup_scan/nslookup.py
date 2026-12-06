#!/usr/bin/env python
# test script by running:
# tbc

import os
import subprocess
import sys
import re

# Register NetAlertX directories
INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from plugin_helper import Plugin_Objects, is_dns_resolver_error  # noqa: E402 [flake8 lint suppression]
from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value  # noqa: E402 [flake8 lint suppression]
from const import logPath  # noqa: E402 [flake8 lint suppression]
from models.device_instance import DeviceInstance  # noqa: E402 [flake8 lint suppression]
import conf  # noqa: E402 [flake8 lint suppression]
from pytz import timezone  # noqa: E402 [flake8 lint suppression]

# Make sure the TIMEZONE for logging is correct
conf.tz = timezone(get_setting_value('TIMEZONE'))

# Make sure log level is initialized correctly
Logger(get_setting_value('LOG_LEVEL'))

pluginName = 'NSLOOKUP'

LOG_PATH = logPath + '/plugins'
LOG_FILE = os.path.join(LOG_PATH, f'script.{pluginName}.log')
RESULT_FILE = os.path.join(LOG_PATH, f'last_result.{pluginName}.log')


def main():
    """Run reverse DNS lookups and write results unless the resolver itself fails."""

    mylog('verbose', [f'[{pluginName}] In script'])

    timeout = get_setting_value('NSLOOKUP_RUN_TIMEOUT')

    # Initialize the Plugin obj output file
    plugin_objects = Plugin_Objects(RESULT_FILE)

    # Create a DeviceInstance instance
    device_handler = DeviceInstance()

    # Retrieve devices
    if get_setting_value("REFRESH_FQDN"):
        devices = device_handler.getAll()
    else:
        devices = device_handler.getUnknown()

    mylog('verbose', [f'[{pluginName}] Devices count: {len(devices)}'])

    # TEST - below is a WINDOWS host IP
    # execute_name_lookup('192.168.1.121', timeout)

    for device in devices:
        domain_name, dns_server, resolver_failed = execute_nslookup(device['devLastIP'], timeout)

        if resolver_failed:
            mylog('minimal', [f'[{pluginName}] DNS resolver failure for {device["devLastIP"]}; skipping result import for this run'])
            return 1

        if domain_name != '':
            plugin_objects.add_object(
                # "MAC", "IP", "Server", "Name"
                primaryId   = device['devMac'],
                secondaryId = device['devLastIP'],
                watched1    = dns_server,
                watched2    = domain_name,
                watched3    = '',
                watched4    = '',
                extra       = '',
                foreignKey  = device['devMac']
            )

    plugin_objects.write_result_file()

    mylog('verbose', [f'[{pluginName}] Script finished'])

    return 0


# ===============================================================================
# Execute scan
# ===============================================================================
def execute_nslookup(ip, timeout):
    """Execute NSLOOKUP for an IP and report whether the resolver itself failed."""

    nslookup_args = ['nslookup', ip]

    # Execute command
    try:
        # try runnning a subprocess with a forced (timeout)  in case the subprocess hangs
        result = subprocess.run(
            nslookup_args,
            capture_output=True,
            timeout=(timeout),
            text=True
        )

        output = result.stdout or ''
        error_output = result.stderr or ''
        combined_output_lower = (output + error_output).lower()

        domain_name = ''
        dns_server = ''

        # Parse output using case-insensitive regular expressions
        domain_pattern = re.compile(r'name\s*=\s*([^\s]+)', re.IGNORECASE)
        server_pattern = re.compile(r'Server:\s+(.+)', re.IGNORECASE)

        domain_match = domain_pattern.search(output)
        server_match = server_pattern.search(output)

        if domain_match:
            domain_name = domain_match.group(1)
            mylog('verbose', [f'[{pluginName}] Domain Name: {domain_name}'])

        if server_match:
            dns_server = server_match.group(1)
            mylog('verbose', [f'[{pluginName}] DNS Server: {dns_server}'])

        negative_answer = any(
            marker in combined_output_lower
            for marker in ('nxdomain', 'non-existent domain', 'no answer')
        )
        resolver_failed = False
        if domain_name == '':
            resolver_failed = is_dns_resolver_error(combined_output_lower) or (result.returncode != 0 and not negative_answer)

        if result.returncode != 0:
            if negative_answer:
                mylog('verbose', [f'[{pluginName}]', f"No PTR record found for IP: {ip}"])
            else:
                mylog('verbose', [f'[{pluginName}]', f'{output} | stderr: {error_output}'])

        return domain_name, dns_server, resolver_failed

    except subprocess.TimeoutExpired:
        mylog('verbose', [f'[{pluginName}] TIMEOUT - the process forcefully terminated as timeout reached'])
        return '', '', True


# ===============================================================================
# BEGIN
# ===============================================================================
if __name__ == '__main__':
    sys.exit(main())
