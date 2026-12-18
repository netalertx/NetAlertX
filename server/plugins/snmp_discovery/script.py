#!/usr/bin/env python

from __future__ import unicode_literals
import subprocess
import getopt
import ipaddress
import re
import argparse
import os
import sys

# Register NetAlertX directories
INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from plugin_helper import Plugin_Objects, handleEmpty, normalize_mac  # noqa: E402 [flake8 lint suppression]
from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value   # noqa: E402 [flake8 lint suppression]
from const import logPath  # noqa: E402 [flake8 lint suppression]
import conf  # noqa: E402 [flake8 lint suppression]
from pytz import timezone  # noqa: E402 [flake8 lint suppression]

# Make sure the TIMEZONE for logging is correct
conf.tz = timezone(get_setting_value('TIMEZONE'))

# Make sure log level is initialized correctly
Logger(get_setting_value('LOG_LEVEL'))

pluginName = "SNMPDSC"

LOG_PATH = logPath + '/plugins'
RESULT_FILE = os.path.join(LOG_PATH, f'last_result.{pluginName}.log')


IPV6_PREFIX = ".1.3.6.1.2.1.4.35.1.4."


def parse_ipv6_neighbour(line):
    """Parse numeric IP-MIB neighbour rows from snmpwalk -On."""
    match = re.fullmatch(
        r"([0-9]+)\.2\.16\.([0-9.]+)\s*=\s*(STRING|Hex-STRING):[ \t]*"
        r"([^\r\n]+?)\s*",
        line[len(IPV6_PREFIX):],
    ) if line.startswith(IPV6_PREFIX) else None
    if not match:
        return None

    try:
        ip = ipaddress.IPv6Address(bytes(map(int, match.group(2).split('.'))))
    except ValueError:
        return None

    # Link-local addresses are interface-scoped, not primary device addresses.
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_loopback:
        return None

    mac_format, raw_mac = match.group(3, 4)
    if mac_format == 'Hex-STRING':
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2}[ \t]+){5}[0-9a-fA-F]{2}", raw_mac):
            return None
        raw_mac = ':'.join(raw_mac.split())

    if not re.fullmatch(r"(?:[0-9a-fA-F]{1,2}:){5}[0-9a-fA-F]{1,2}", raw_mac):
        return None
    mac = normalize_mac(raw_mac)
    if mac == "00:00:00:00:00:00" or int(mac[:2], 16) & 1:
        return None
    return mac, str(ip)


def get_router_address(args):
    """Extract AGENT from the documented snmpwalk syntax, with optional OID."""
    # Net-SNMP short options that take arguments include -O (output format)
    # and the SNMPv3 credentials/options. getopt supports attached values, too.
    try:
        _, positionals = getopt.getopt(
            args[1:], "a:A:c:dD:e:E:hHI:l:L:m:M:n:O:P:r:t:u:v:Vx:X:Y:Z:C:"
        )
    except getopt.GetoptError:
        # Discovery can still run with other Net-SNMP options; do not guess
        # at the router address or risk recording an option/credential.
        return ""
    return positionals[0] if 1 <= len(positionals) <= 2 else ""


def main():
    """
    Query each configured router's SNMP neighbour table, write discovered devices
    to the result file, and exit non-zero without overwriting that file if
    every router's snmpwalk failed/timed out this cycle.
    """
    mylog('verbose', f"[{pluginName}] In script ")

    # init global variables
    global snmpWalkCmds

    parser = argparse.ArgumentParser(description='Discover devices via SNMP IPv4 ARP and IPv6 neighbour tables.')
    parser.add_argument(
        'routers',
        action="store",
        help="IP(s) of routers, separated by comma (,) if passing multiple"
    )

    values = parser.parse_args()

    timeoutSetting = get_setting_value("SNMPDSC_RUN_TIMEOUT")

    plugin_objects = Plugin_Objects(RESULT_FILE)

    # failed_count tracks routers whose snmpwalk failed/timed out - distinct
    # from a router legitimately returning no entries, since a real failure
    # isn't the same as a clean "found nothing" result. Only treated as a
    # fully untrusted run (see below) when every router failed - a partial
    # failure still has real, trustworthy data from the routers that worked.
    failed_count = 0
    total_commands = 0

    if values.routers:
        snmpWalkCmds = values.routers.split('=')[1].replace('\'', '')

        if ',' in snmpWalkCmds:
            commands = snmpWalkCmds.split(',')
        else:
            commands = [snmpWalkCmds]

        total_commands = len(commands)

        for cmd in commands:
            mylog('verbose', [f"[{pluginName}] Router snmpwalk command: ", cmd])
            # split the string, remove white spaces around each item, and exclude any empty strings
            snmpwalkArgs = [arg.strip() for arg in cmd.split(' ') if arg.strip()]

            router_address = get_router_address(snmpwalkArgs)

            # Execute N probes and insert in list
            probes = 1  # N probes

            for _ in range(probes):
                try:
                    output = subprocess.check_output(
                        snmpwalkArgs,
                        universal_newlines=True,
                        stderr=subprocess.STDOUT,
                        timeout=(timeoutSetting)
                    )
                except subprocess.CalledProcessError as e:
                    failed_count += 1
                    mylog('none', [f"[{pluginName}] ERROR: ", e.output])
                    continue
                except subprocess.TimeoutExpired:
                    failed_count += 1
                    mylog('none', [f"[{pluginName}] TIMEOUT - snmpwalk forcefully terminated for: ", cmd])
                    continue

                mylog('verbose', [f"[{pluginName}] output: ", output])

                lines = output.split('\n')

                for line in lines:

                    if line.startswith(IPV6_PREFIX):
                        neighbour = parse_ipv6_neighbour(line)
                        if neighbour:
                            macAddress, ipAddress = neighbour
                            mylog('verbose', [f"[{pluginName}] IPv6: {ipAddress} MAC: {macAddress}"])
                            plugin_objects.add_object(
                                primaryId=handleEmpty(macAddress),
                                secondaryId=handleEmpty(ipAddress),
                                watched1='(unknown)',
                                watched2=handleEmpty(router_address),
                                extra=handleEmpty(line),
                                foreignKey=handleEmpty(macAddress)
                            )
                        continue

                    tmpSplt = line.split('"')

                    # Expected Format:
                    # mib-2.3.1.1.2.15.1.192.168.1.14 "2C F4 32 18 61 43 "
                    if len(tmpSplt) == 3:

                        ipStr = tmpSplt[0].split('.')[-4:]  # Get the last 4 elements to extract the IP
                        macStr = tmpSplt[1].split()  # Split on any whitespace run, discarding empty tokens

                        if len(ipStr) == 4:
                            macAddress = normalize_mac(':'.join(macStr))
                            ipAddress = '.'.join(ipStr)

                            mylog('verbose', [f"[{pluginName}] IP: {ipAddress} MAC: {macAddress}"])

                            plugin_objects.add_object(
                                primaryId   = handleEmpty(macAddress),
                                secondaryId = handleEmpty(ipAddress.strip()),  # Remove leading/trailing spaces from IP
                                watched1    = '(unknown)',
                                watched2    = handleEmpty(router_address),  # router IP
                                extra       = handleEmpty(line),
                                foreignKey  = handleEmpty(macAddress)  # Use the primary ID as the foreign key
                            )
                        else:
                            mylog('verbose', [f"[{pluginName}] ipStr does not seem to contain a valid IP:", ipStr])

                    # Expected Format:
                    # IP-MIB::ipNetToMediaPhysAddress.17.10.10.3.202 = STRING: f8:81:1a:ef:ef:ef
                    elif "ipNetToMediaPhysAddress" in line and "=" in line and "STRING:" in line:

                        # Split on "=" → ["IP-MIB::ipNetToMediaPhysAddress.xxx.xxx.xxx.xxx ", " STRING: aa:bb:cc:dd:ee:ff"]
                        left, right = line.split("=", 1)

                        # Extract the MAC (right side)
                        macAddress = right.split("STRING:")[-1].strip()
                        macAddress = normalize_mac(macAddress)

                        # Extract IP address from the left side
                        # tail of the OID: last 4 integers = IPv4 address
                        oid_parts = left.strip().split('.')
                        ip_parts  = oid_parts[-4:]
                        ipAddress = ".".join(ip_parts)

                        mylog('verbose', [f"[{pluginName}] (fallback) IP: {ipAddress} MAC: {macAddress}"])

                        plugin_objects.add_object(
                            primaryId   = handleEmpty(macAddress),
                            secondaryId = handleEmpty(ipAddress),
                            watched1    = '(unknown)',
                            watched2    = handleEmpty(router_address),
                            extra       = handleEmpty(line),
                            foreignKey  = handleEmpty(macAddress)
                        )

                        continue

                    # Expected Format:
                    # ipNetToMediaPhysAddress[3][192.168.1.9] 6C:6C:6C:6C:6C:b6C1
                    elif line.startswith('ipNetToMediaPhysAddress'):
                        # Format: snmpwalk -OXsq output
                        parts = line.split()
                        if len(parts) == 2:

                            ipAddress  = parts[0].split('[')[-1][:-1]
                            macAddress = normalize_mac(parts[1])

                            mylog('verbose', [f"[{pluginName}] IP: {ipAddress} MAC: {macAddress}"])

                            plugin_objects.add_object(
                                primaryId   = handleEmpty(macAddress),
                                secondaryId = handleEmpty(ipAddress.strip()),
                                watched1    = '(unknown)',
                                watched2    = handleEmpty(router_address),
                                extra       = handleEmpty(line),
                                foreignKey  = handleEmpty(macAddress)
                            )

    if failed_count > 0:
        mylog('none', [f"[{pluginName}] One or more routers failed/timed out this cycle."])

    if total_commands > 0 and failed_count == total_commands:
        # Every router failed - there's no trustworthy data at all this run.
        # Don't overwrite the last known-good result file (sync.py forwards
        # whatever's on disk with no awareness of this script's exit code)
        # and exit non-zero so the core runner's subprocess_ok tracking
        # excludes this cycle locally too - same all-or-nothing semantics a
        # full script crash already has today.
        mylog('none', [f"[{pluginName}] Every router failed - not overwriting the last known-good result."])
        sys.exit(1)

    mylog('verbose', [f"[{pluginName}] Entries found: ", len(plugin_objects)])

    plugin_objects.write_result_file()


# BEGIN
if __name__ == '__main__':
    main()
