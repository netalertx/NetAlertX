#!/usr/bin/env python
import os
import sys
import subprocess

# Define the installation path and extend the system path for plugin imports
INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from plugin_helper import Plugin_Objects, is_dns_resolver_error  # noqa: E402 [flake8 lint suppression]
from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from const import logPath  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value   # noqa: E402 [flake8 lint suppression]
from models.device_instance import DeviceInstance  # noqa: E402 [flake8 lint suppression]
import conf  # noqa: E402 [flake8 lint suppression]
from pytz import timezone  # noqa: E402 [flake8 lint suppression]

# Make sure the TIMEZONE for logging is correct
conf.tz = timezone(get_setting_value('TIMEZONE'))

# Make sure log level is initialized correctly
Logger(get_setting_value('LOG_LEVEL'))

pluginName = 'DIGSCAN'

# Define the current path and log file paths
LOG_PATH = logPath + '/plugins'
LOG_FILE = os.path.join(LOG_PATH, f'script.{pluginName}.log')
RESULT_FILE = os.path.join(LOG_PATH, f'last_result.{pluginName}.log')

# Initialize the Plugin obj output file
plugin_objects = Plugin_Objects(RESULT_FILE)


def main():
    """Run reverse DNS lookups and write results unless the resolver itself fails."""
    mylog('verbose', [f'[{pluginName}] In script'])

    timeout = get_setting_value('DIGSCAN_RUN_TIMEOUT')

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
        domain_name, dns_server, resolver_failed = execute_name_lookup(device['devLastIP'], timeout)

        if resolver_failed:
            mylog('minimal', [f'[{pluginName}] DNS resolver failure for {device["devLastIP"]}; skipping result import for this run'])
            return 1

        if domain_name != '':
            plugin_objects.add_object(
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


def parse_dig_short_output(output):
    """Return the first non-diagnostic answer line from dig +short output."""
    for line in output.splitlines():
        hostname = line.strip()
        if hostname and not hostname.startswith(';;'):
            return hostname
    return ''


# ===============================================================================
# Execute scan
# ===============================================================================
def execute_name_lookup(ip, timeout):
    """Execute DIG for an IP and report whether the resolver itself failed."""

    args = ['dig', '+short', '-x', ip]

    # Execute command
    try:
        mylog('verbose', [f'[{pluginName}] DEBUG CMD :', args])

        # try runnning a subprocess with a forced (timeout)  in case the subprocess hangs
        result = subprocess.run(
            args,
            capture_output=True,
            timeout=(timeout),
            text=True
        )

        output = result.stdout or ''
        error_output = result.stderr or ''

        mylog('verbose', [f'[{pluginName}] DEBUG OUTPUT : {output.strip()}'])

        domain_name = parse_dig_short_output(output)
        dns_server = ''
        resolver_failed = result.returncode != 0 or (domain_name == '' and is_dns_resolver_error(output + error_output))

        if result.returncode != 0:
            mylog('verbose', [f'[{pluginName}] ⚠ ERROR - {output} | stderr: {error_output}'])

        mylog('verbose', [f'[{pluginName}] Domain Name: {domain_name}'])

        return domain_name, dns_server, resolver_failed

    except subprocess.TimeoutExpired:
        mylog('verbose', [f'[{pluginName}] TIMEOUT - the process forcefully terminated as timeout reached'])
        return '', '', True


if __name__ == '__main__':
    sys.exit(main())
