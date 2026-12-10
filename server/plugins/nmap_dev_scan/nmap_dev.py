#!/usr/bin/env python
# test script by running:
# tbc

import os
import subprocess
import sys
import re
import nmap

# Register NetAlertX directories
INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from plugin_helper import Plugin_Objects  # noqa: E402 [flake8 lint suppression]
from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value  # noqa: E402 [flake8 lint suppression]
from const import logPath  # noqa: E402 [flake8 lint suppression]
from utils.crypto_utils import string_to_fake_mac  # noqa: E402 [flake8 lint suppression]
import conf  # noqa: E402 [flake8 lint suppression]
from pytz import timezone  # noqa: E402 [flake8 lint suppression]

# Make sure the TIMEZONE for logging is correct
conf.tz = timezone(get_setting_value('TIMEZONE'))

# Make sure log level is initialized correctly
Logger(get_setting_value('LOG_LEVEL'))

pluginName = 'NMAPDEV'


LOG_PATH = logPath + '/plugins'
LOG_FILE = os.path.join(LOG_PATH, f'script.{pluginName}.log')
RESULT_FILE = os.path.join(LOG_PATH, f'last_result.{pluginName}.log')


def main():

    mylog('verbose', [f'[{pluginName}] In script'])

    timeout = get_setting_value('NMAPDEV_RUN_TIMEOUT')
    fakeMac = get_setting_value('NMAPDEV_FAKE_MAC')
    subnets = get_setting_value('SCAN_SUBNETS')
    args    = get_setting_value('NMAPDEV_ARGS')

    mylog('verbose', [f'[{pluginName}] subnets: ', subnets])
    mylog('verbose', [f'[{pluginName}] args: ', args])

    # Initialize the Plugin obj output file
    plugin_objects = Plugin_Objects(RESULT_FILE)

    unique_devices, any_failed, all_failed = execute_scan(subnets, timeout, fakeMac, args)

    mylog('verbose', [f'[{pluginName}] Devices found: {len(unique_devices)}'])

    for device in unique_devices:

        plugin_objects.add_object(
            # "MAC", "IP", "Name", "Vendor", "Interface"
            primaryId   = device['mac'].lower(),
            secondaryId = device['ip'],
            watched1    = device['name'],
            watched2    = device['vendor'],
            watched3    = device['interface'],
            watched4    = '',
            extra       = '',
            foreignKey  = device['mac']
        )

    if any_failed:
        mylog('none', [f"[{pluginName}] One or more interfaces failed/timed out this cycle."])

    if all_failed:
        # Every interface failed - there's no trustworthy data at all this
        # run. Don't overwrite the last known-good result file (sync.py
        # forwards whatever's on disk with no awareness of this script's
        # exit code) and exit non-zero so the core runner's subprocess_ok
        # tracking excludes this cycle locally too - same all-or-nothing
        # semantics a full script crash already has today.
        mylog('none', [f"[{pluginName}] Every interface failed - not overwriting the last known-good result."])
        sys.exit(1)

    plugin_objects.write_result_file()

    mylog('verbose', [f'[{pluginName}] Script finished'])

    return 0


# ===============================================================================
# Execute scan
# ===============================================================================
def execute_scan(subnets_list, timeout, fakeMac, args):
    """
    Scan every interface in subnets_list and return (devices_list, any_failed, all_failed).

    any_failed is True if any interface's scan crashed/timed out - distinct
    from an interface legitimately returning no hosts, since a successful
    -oX - call always emits a non-empty XML document. all_failed is True
    only when every interface failed, i.e. there is no trustworthy data at
    all this cycle - a caller should only treat the whole run as untrusted
    in that case. Treating a partial failure the same as a total one would
    discard the interfaces that *did* succeed too, which is a worse outcome
    than today's existing per-interface-failure behavior, not a safer one.
    """
    devices_list = []
    failed_count = 0

    for interface in subnets_list:
        nmap_output = execute_scan_on_interface(interface, timeout, args)

        # mylog('verbose', [f"[{pluginName}] nmap_output XML: ", nmap_output])

        if nmap_output:  # Proceed only if nmap output is not empty
            # Parse the XML output using python-nmap
            devices = parse_nmap_xml(nmap_output, interface, fakeMac)

            for device in devices:
                # Append to devices_list only if both IP and MAC addresses are present
                if device.get('ip') and device.get('mac'):
                    devices_list.append(device)
                else:
                    # Log an error if either IP or MAC address is missing
                    mylog('verbose', [f"[{pluginName}] Skipped (Not enough info in output): ", device])
        else:
            failed_count += 1
            mylog('verbose', [f"[{pluginName}] No output received for interface: ", interface])

    any_failed = failed_count > 0
    all_failed = len(subnets_list) > 0 and failed_count == len(subnets_list)
    return devices_list, any_failed, all_failed


def execute_scan_on_interface(interface, timeout, args):
    """
    Run nmap against a single interface and return its raw XML output, or
    "" if the call failed or timed out.
    """
    # Remove unsupported VLAN flags
    interface = re.sub(r'--vlan=\S+', '', interface).strip()

    # Prepare command arguments
    scan_args = args.split() + interface.replace('--interface=', '-e ').split()

    mylog('verbose', [f'[{pluginName}] scan_args: ', scan_args])

    try:
        result = subprocess.check_output(
            scan_args,
            universal_newlines=True,
            timeout=timeout
        )
    except subprocess.CalledProcessError as e:
        error_type = type(e).__name__
        result = ""
        mylog('verbose', [f'[{pluginName}] ERROR: ', error_type])
    except subprocess.TimeoutExpired:
        result = ""
        mylog('verbose', [f'[{pluginName}] TIMEOUT - nmap forcefully terminated for interface: ', interface])

    return result


def parse_nmap_xml(xml_output, interface, fakeMac):
    devices_list = []

    try:
        nm = nmap.PortScanner()
        nm.analyse_nmap_xml_scan(xml_output)

        mylog('verbose', [f'[{pluginName}] Number of hosts: ', len(nm.all_hosts())])

        for host in nm.all_hosts():
            hostname = nm[host].hostname() or '(unknown)'

            ip = nm[host]['addresses']['ipv4'] if 'ipv4' in nm[host]['addresses'] else ''
            mac = nm[host]['addresses']['mac'] if 'mac' in nm[host]['addresses'] else ''

            mylog('verbose', [f'[{pluginName}] nm[host]: ', nm[host]])

            vendor = ''

            if nm[host]['vendor']:
                mylog('verbose', [f'[{pluginName}] entry: ', nm[host]['vendor']])

                for key, value in nm[host]['vendor'].items():
                    vendor = value
                    break

            # Log debug information
            mylog('verbose', [f"[{pluginName}] Hostname: {hostname}, IP: {ip}, MAC: {mac}, Vendor: {vendor}"])

            # Only include devices with both IP and MAC addresses
            if (ip != '' and mac != '') or (ip != '' and fakeMac):

                if mac == '' and fakeMac:
                    mac = string_to_fake_mac(ip)

                devices_list.append({
                    'name': hostname,
                    'ip': ip,
                    'mac': mac,
                    'vendor': vendor,
                    'interface': interface
                })
            else:
                # MAC or IP missing
                mylog('verbose', [f"[{pluginName}] Skipping: {hostname}, IP or MAC missing, or NMAPDEV_FAKE_MAC setting not enabled"])

    except Exception as e:
        mylog('verbose', [f"[{pluginName}] Error parsing nmap XML: ", str(e)])

    return devices_list


# ===============================================================================
# BEGIN
# ===============================================================================
if __name__ == '__main__':
    main()
