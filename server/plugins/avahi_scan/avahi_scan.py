#!/usr/bin/env python3
import os
import sys
import socket
import signal
import ipaddress
from zeroconf import Zeroconf

INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from plugin_helper import Plugin_Objects  # noqa: E402 [flake8 lint suppression]
from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from const import logPath  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value  # noqa: E402 [flake8 lint suppression]
from models.device_instance import DeviceInstance  # noqa: E402 [flake8 lint suppression]
import conf  # noqa: E402 [flake8 lint suppression]
from pytz import timezone  # noqa: E402 [flake8 lint suppression]

# Configure timezone and logging
conf.tz = timezone(get_setting_value("TIMEZONE"))
Logger(get_setting_value("LOG_LEVEL"))

pluginName = "AVAHISCAN"

# Define log paths
LOG_PATH = os.path.join(logPath, "plugins")
LOG_FILE = os.path.join(LOG_PATH, f"script.{pluginName}.log")
RESULT_FILE = os.path.join(LOG_PATH, f"last_result.{pluginName}.log")

# Initialize plugin results
plugin_objects = Plugin_Objects(RESULT_FILE)


# =============================================================================
# Helper functions
# =============================================================================

class _MDNSLookupTimeout(Exception):
    """Raised by the SIGALRM handler below when a single lookup exceeds its
    per-device budget."""


def _raise_mdns_timeout(signum, frame):
    raise _MDNSLookupTimeout()


def resolve_mdns_name(ip: str, timeout: int = 5) -> str:
    """
    Attempts to resolve a hostname via multicast DNS using the Zeroconf library.

    Args:
        ip (str): The IP address to resolve.
        timeout (int): Timeout in seconds for mDNS resolution.

    Returns:
        str: Resolved hostname (or empty string if not found).
    """
    mylog("debug", [f"[{pluginName}] Resolving mDNS for {ip}"])

    # Convert string IP to an address object
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        mylog("none", [f"[{pluginName}] Invalid IP: {ip}"])
        return ""

    # Reverse lookup name, e.g. "121.1.168.192.in-addr.arpa"
    if addr.version == 4:
        rev_name = ipaddress.ip_address(ip).reverse_pointer
    else:
        rev_name = ipaddress.ip_address(ip).reverse_pointer

    # socket.getnameinfo() talks directly to the libc resolver and never
    # goes through a Python socket object, so socket.setdefaulttimeout()
    # has no effect on it - a SIGALRM is the only portable way to bound a
    # single slow/unreachable host's lookup. Without this, one unresponsive
    # device can silently eat the entire run's shared RUN_TIMEOUT budget
    # (scaled across the device list via config.json's "timeoutMultiplier"),
    # getting the whole script SIGKILLed with no partial results written.
    previous_handler = signal.signal(signal.SIGALRM, _raise_mdns_timeout)
    signal.alarm(max(1, int(timeout)))
    try:
        zeroconf = Zeroconf()
        hostname = socket.getnameinfo((ip, 0), socket.NI_NAMEREQD)[0]
        zeroconf.close()
        if hostname and hostname != ip:
            mylog("debug", [f"[{pluginName}] Found mDNS name (rev_name): {hostname} ({rev_name})"])
            return hostname
    except _MDNSLookupTimeout:
        mylog("debug", [f"[{pluginName}] mDNS lookup for {ip} exceeded {timeout}s, skipping"])
    except Exception as e:
        mylog("debug", [f"[{pluginName}] Zeroconf lookup failed for {ip}: {e}"])
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous_handler)
        try:
            zeroconf.close()
        except Exception:
            pass

    return ""


# =============================================================================
# Main logic
# =============================================================================

def main():
    mylog("verbose", [f"[{pluginName}] Script started"])

    timeout = get_setting_value("AVAHISCAN_RUN_TIMEOUT")
    use_mock = "--mockdata" in sys.argv

    if use_mock:
        mylog("verbose", [f"[{pluginName}] Running in MOCK mode"])
        devices = [
            {"devMac": "00:11:22:33:44:55", "devLastIP": "192.168.1.121"},
            {"devMac": "00:11:22:33:44:56", "devLastIP": "192.168.1.9"},
            {"devMac": "00:11:22:33:44:57", "devLastIP": "192.168.1.82"},
        ]
    else:
        device_handler = DeviceInstance()
        devices = (
            device_handler.getAll()
            if get_setting_value("REFRESH_FQDN")
            else device_handler.getUnknown()
        )

    mylog("verbose", [f"[{pluginName}] Devices count: {len(devices)}"])

    for device in devices:
        ip = device["devLastIP"]
        mac = device["devMac"]

        hostname = resolve_mdns_name(ip, timeout)

        if hostname:
            plugin_objects.add_object(
                primaryId=mac,
                secondaryId=ip,
                watched1="",
                watched2=hostname,
                watched3="",
                watched4="",
                extra="",
                foreignKey=mac,
            )

    plugin_objects.write_result_file()

    mylog("verbose", [f"[{pluginName}] Script finished"])
    return 0


# =============================================================================
# Entrypoint
# =============================================================================
if __name__ == "__main__":
    main()
