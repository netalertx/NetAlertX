import pytz
from pytz import all_timezones
import sys
import os
import re
import base64
import json
from dataclasses import dataclass, field, fields
from typing import Optional

INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')

sys.path.append(f"{INSTALL_PATH}/server/plugins")
sys.path.append(f'{INSTALL_PATH}/server')

from logger import mylog, Logger  # noqa: E402 [flake8 lint suppression]
from utils.datetime_utils import timeNowUTC  # noqa: E402 [flake8 lint suppression]
from const import default_tz, fullConfPath  # noqa: E402 [flake8 lint suppression]
from helper import get_setting_value  # noqa: E402 [flake8 lint suppression]

# Make sure log level is initialized correctly
Logger(get_setting_value('LOG_LEVEL'))


# -------------------------------------------------------------------------------
@dataclass
class ScanSubnet:
    raw: str
    subnet: str
    interface: str | None = None
    vlan: str | None = None
    resolved_interface: str | None = None


# -------------------------------------------------------------------------------
def parse_scan_subnets(scan_subnets):
    """Parse SCAN_SUBNETS entries into structured objects."""

    results = []

    for entry in scan_subnets:

        interface_match = re.search(r'--interface=([^\s]+)', entry)
        interface = interface_match.group(1) if interface_match else None

        vlan_match = re.search(r'--vlan=(\d+)', entry)
        vlan = vlan_match.group(1) if vlan_match else None

        resolved_interface = interface

        if interface and vlan:
            vlan_interface = f"{interface}.{vlan}"

            if os.path.exists(f"/sys/class/net/{vlan_interface}"):
                resolved_interface = vlan_interface

        subnet = re.sub(r'\s+--interface=[^\s]+', '', entry)
        subnet = re.sub(r'\s+--vlan=\d+', '', subnet)

        results.append(
            ScanSubnet(
                raw=entry,
                subnet=subnet.strip(),
                interface=interface,
                vlan=vlan,
                resolved_interface=resolved_interface,
            )
        )

    return results


# -------------------------------------------------------------------------------
def read_config_file():
    """
    retuns dict on the config file key:value pairs
    config_dir[key]
    """

    filename = fullConfPath

    print('[plugin_helper] reading config file')

    # load the variables from .conf
    with open(filename, "r") as file:
        code = compile(file.read(), filename, "exec")

    confDict = {}  # config dictionary
    exec(code, {"__builtins__": {}}, confDict)
    return confDict


configFile = read_config_file()
timeZoneSetting = configFile.get('TIMEZONE', default_tz)
if timeZoneSetting not in all_timezones:
    timeZoneSetting = default_tz
timeZone = pytz.timezone(timeZoneSetting)


# -------------------------------------------------------------------
# Sanitizes plugin output
def handleEmpty(input):
    if not input:
        return 'null'
    else:
        # Validate and sanitize message content
        # Remove potentially problematic characters in string
        if isinstance(input, str):
            input = re.sub(r'[^\x00-\x7F]+', ' ', input)
            input = input.replace('\n', '')  # Removing new lines
        return input


# -------------------------------------------------------------------
# Sanitizes string
def rmBadChars(input):

    input = handleEmpty(input)
    input = input.replace("'", '_')  # Removing ' (single quotes)

    return input


# -------------------------------------------------------------------
# check if this is a router IP
def is_typical_router_ip(ip_address):
    # List of common default gateway IP addresses
    common_router_ips = [
        "192.168.0.1", "192.168.1.1", "192.168.1.254", "192.168.0.254",
        "10.0.0.1", "10.1.1.1", "192.168.2.1", "192.168.10.1", "192.168.11.1",
        "192.168.100.1", "192.168.101.1", "192.168.123.254", "192.168.223.1",
        "192.168.31.1", "192.168.8.1", "192.168.254.254", "192.168.50.1",
        "192.168.3.1", "192.168.4.1", "192.168.5.1", "192.168.9.1",
        "192.168.15.1", "192.168.16.1", "192.168.20.1", "192.168.30.1",
        "192.168.42.1", "192.168.62.1", "192.168.178.1", "192.168.1.1",
        "192.168.1.254", "192.168.0.1", "192.168.0.10", "192.168.0.100",
        "192.168.0.254"
    ]

    return ip_address in common_router_ips


# -------------------------------------------------------------------
# Check if a valid MAC address
def is_mac(input):
    input_str = str(input).lower().strip()  # Convert to string and lowercase so non-string values won't raise errors

    # Full MAC (6 octets) e.g. aa:bb:cc:dd:ee:ff
    full_mac_re = re.compile(r"^[0-9a-f]{2}([-:]?)[0-9a-f]{2}(\1[0-9a-f]{2}){4}$")

    # Wildcard prefix format: exactly 3 octets followed by a trailing '*' component
    # Examples: aa:bb:cc:*
    wildcard_re = re.compile(r"^[0-9a-f]{2}[-:]?[0-9a-f]{2}[-:]?[0-9a-f]{2}[-:]?\*$")

    if full_mac_re.match(input_str) or wildcard_re.match(input_str):
        return True

    # If it's not a MAC address or allowed wildcard pattern, log the input
    mylog('verbose', [f'[is_mac] not a MAC: {input_str}'])

    return False


# -------------------------------------------------------------------
def decodeBase64(inputParamBase64):

    # Printing the input list to check its content.
    mylog('debug', ['[Plugins] Helper base64 input: ', input])
    print('[Plugins] Helper base64 input: ')
    print(input)

    # Extract the base64-encoded subnet information from the first element
    # The format of the element is assumed to be like 'param=b<base64-encoded-data>'.
    # Printing the extracted base64-encoded information.
    mylog('debug', ['[Plugins] Helper base64 inputParamBase64: ', inputParamBase64])

    # Decode the base64-encoded subnet information to get the actual subnet information in ASCII format.
    result = base64.b64decode(inputParamBase64).decode('ascii')

    # Print the decoded subnet information.
    mylog('debug', ['[Plugins] Helper base64 result: ', result])

    return result


# -------------------------------------------------------------------
def decode_settings_base64(encoded_str, convert_types=True):
    """
    Decodes a base64-encoded JSON list of settings into a dict.

    Each setting entry format:
        [group, key, type, value]

    Example:
        [
            ["group", "name", "string", "Home - local"],
            ["group", "base_url", "string", "https://..."],
            ["group", "api_version", "integer", "2"],
            ["group", "verify_ssl", "boolean", "False"]
        ]

    Returns:
        {
            "name": "Home - local",
            "base_url": "https://...",
            "api_version": 2,
            "verify_ssl": False
        }
    """
    decoded_json = base64.b64decode(encoded_str).decode("utf-8")
    settings_list = json.loads(decoded_json)

    settings_dict = {}
    for _, key, _type, value in settings_list:
        if convert_types:
            _type_lower = _type.lower()
            if _type_lower == "boolean":
                settings_dict[key] = value.lower() == "true"
            elif _type_lower == "integer":
                settings_dict[key] = int(value)
            elif _type_lower == "float":
                settings_dict[key] = float(value)
            else:
                settings_dict[key] = value
        else:
            settings_dict[key] = value

    return settings_dict


# -------------------------------------------------------------------
def normalize_mac(mac):
    """
    normalize a mac address to the standard format with colon separators.
    for example, "AA-BB-CC-DD-EE-FF" will be normalized to "aa:bb:cc:dd:ee:ff".
    wildcard mac addresses like "AA:BB:CC:*" will be normalized to "aa:bb:cc:*".

    :param mac: the mac address to normalize.
    :return: the normalized mac address (lowercase).
    """
    s = str(mac).strip().lower()

    if s == "internet":
        return "internet"

    # determine separator if present, prefer colon, then hyphen
    if ':' in s:
        parts = s.split(':')
    elif '-' in s:
        parts = s.split('-')
    else:
        # no explicit separator; attempt to split every two chars
        parts = [s[i:i + 2] for i in range(0, len(s), 2)]

    normalized_parts = []
    for part in parts:
        part = part.strip()
        if part == '*':
            normalized_parts.append('*')
        else:
            # ensure two hex digits
            normalized_parts.append(part.zfill(2))

    # use colon as canonical separator
    return ':'.join(normalized_parts)


# -------------------------------------------------------------------
_UNSAFE_TEXT_RE = re.compile(r'[<>\x00-\x08\x0b\x0c\x0e-\x1f]')  # tag delimiters + control chars (tab/LF/CR kept)


def sanitize_plugin_text(value):
    """
    Strip HTML tag-delimiter and control characters from a plugin-sourced
    value. Applied to every plugin field by default in plugin_object_class
    (server/plugin.py) - skip only via a column's config.json
    'allow_raw_text: true'. Defense-in-depth only - every renderer must
    still escape on display, this does not replace that. Stripping (not
    HTML-encoding) avoids double-encoding wherever the value is later
    escaped for display. Deliberately does not truncate: length-limiting is
    a data-integrity/DoS concern, not an XSS one, and belongs in a separate
    mechanism if ever added.

    :param value: the plugin-sourced value to sanitize, or None.
    :return: the sanitized value, or None if value was None.
    """
    if value is None:
        return value
    return _UNSAFE_TEXT_RE.sub('', str(value))


# -------------------------------------------------------------------
_RESULT_ROW_DELIMITERS_RE = re.compile(r'[\r\n|]')


def sanitize_plugin_result_value(value):
    """Replace result-file row and column delimiter characters with spaces."""
    if value is None:
        return value
    return _RESULT_ROW_DELIMITERS_RE.sub(' ', str(value))


# -------------------------------------------------------------------
_DNS_RESOLVER_ERROR_MARKERS = (
    'communications error',
    'connection refused',
    'no servers could be reached',
    'no response from server',
    'timed out',
)


def is_dns_resolver_error(output):
    """Return True when command output indicates the DNS resolver itself could not be reached."""
    if not output:
        return False
    output_lower = str(output).lower()
    return any(marker in output_lower for marker in _DNS_RESOLVER_ERROR_MARKERS)


# -------------------------------------------------------------------
def per_item_timeout(run_timeout, item_count, floor=1):
    """
    Divide a RUN_TIMEOUT budget evenly across `item_count` sequential
    operations (e.g. one HTTP call per queued notification) so no single
    item can consume the whole script's kill-timeout - the core plugin
    runner (server/plugin.py) enforces RUN_TIMEOUT as the entire
    subprocess's hard timeout, not a per-call one.

    Returns run_timeout unchanged when there's 0 or 1 items, so the common
    single-item case sees no behavior change. For a config-declared,
    known-length list (e.g. a subnets/IPs setting), prefer the config.json
    "timeoutMultiplier" mechanism instead - it scales the outer timeout up
    rather than dividing the inner one down. Use this helper for
    runtime-variable-length loops (e.g. a notification queue) where
    timeoutMultiplier doesn't apply.
    """
    if item_count <= 1:
        return run_timeout
    return max(floor, run_timeout // item_count)


def _scan_column(column):
    """Return a ScanFields attribute default (None) tagged with the CurrentScan / Plugins_* column it feeds."""
    return field(default=None, metadata={"column": column})


@dataclass
class ScanFields:
    """
    Dedicated, typed, optional-everything slot for a plugin to populate a
    named CurrentScan column directly, instead of squatting on a generic
    helpVal1-4/watchedValue1-4 slot via a config.json mapped_to_column
    declaration. Passed as Plugin_Object's/Plugin_Objects.add_object()'s
    single optional scan_fields keyword argument - see
    docs/PLUGINS_DEV_DATA_CONTRACT.md for the full wire-format contract.
    Every attribute defaults to None; only an actually-omitted value falls
    back to the wire format's "null" sentinel (same convention as
    helpVal1-4) - a plugin passing a real 0/False/"" must have it survive.
    """
    presence: Optional[bool] = _scan_column("scanPresence")
    createsDevice: Optional[bool] = _scan_column("scanCreatesDevice")
    notificationMode: Optional[str] = _scan_column("scanNotificationMode")
    site: Optional[str] = _scan_column("scanSite")
    parentMAC: Optional[str] = _scan_column("scanParentMAC")
    parentPort: Optional[str] = _scan_column("scanParentPort")
    vendor: Optional[str] = _scan_column("scanVendor")
    name: Optional[str] = _scan_column("scanName")
    type: Optional[str] = _scan_column("scanType")
    ssid: Optional[str] = _scan_column("scanSSID")
    vlan: Optional[str] = _scan_column("scanVlan")
    lastConnection: Optional[str] = _scan_column("scanLastConnection")
    lastQuery: Optional[str] = _scan_column("scanLastQuery")
    syncHubNode: Optional[str] = _scan_column("scanSyncHubNode")
    favorite: Optional[bool] = _scan_column("scanFavorite")
    staticIP: Optional[bool] = _scan_column("scanStaticIP")
    isNew: Optional[bool] = _scan_column("scanIsNew")
    isArchived: Optional[bool] = _scan_column("scanIsArchived")


# Canonical wire-format order for the eighteen ScanFields attributes - the
# writer (Plugin_Object.write()) and the reader (server/plugin.py's
# execute_plugin()/plugin_object_class.__init__) both derive their column
# order from this single tuple, never re-list the names independently.
SCAN_FIELDS_NAMES = tuple(f.name for f in fields(ScanFields))

# Result-line shapes a plugin may print: the 9 mandatory columns, plus the four
# helpVal values (13), plus the scan values. The last four scan values (the
# new-device flags) were added after the first fourteen, so a line of
# 13 + SCAN_FIELDS_LEGACY_COUNT columns from an older plugin stays valid and
# its missing trailing values read as "not supplied".
RESULT_BASE_COLUMNS = 9
RESULT_HELP_COLUMNS = 13
SCAN_FIELDS_LEGACY_COUNT = 14
RESULT_COLUMN_COUNTS = (
    RESULT_BASE_COLUMNS,
    RESULT_HELP_COLUMNS,
    RESULT_HELP_COLUMNS + SCAN_FIELDS_LEGACY_COUNT,
    RESULT_HELP_COLUMNS + len(SCAN_FIELDS_NAMES),
)

# The boolean-shaped attributes need "1"/"0"/"null" serialization (see
# Plugin_Object.write()), not a bare str(bool) - every other attribute is
# Optional[str] and serializes like any other plugin text field.
SCAN_FIELDS_BOOLEAN_NAMES = ("presence", "createsDevice", "favorite", "staticIP", "isNew", "isArchived")

# The twelve Optional[str] attributes - these are the ones server/plugin.py
# must run through sanitize_plugin_text() unconditionally (no
# allow_raw_text opt-out, same treatment as foreignKey) since none of them
# has, or is required to have, a database_column_definitions entry to
# attach an opt-out flag to. The boolean-shaped names above are never
# free text (their wire values are constrained to "0"/"1"/"null") and are
# deliberately excluded here.
SCAN_FIELDS_STRING_NAMES = tuple(n for n in SCAN_FIELDS_NAMES if n not in SCAN_FIELDS_BOOLEAN_NAMES)

# Attribute name -> the CurrentScan column it feeds, read from each ScanFields
# attribute's own "column" tag (a computed "scan" + attr.capitalize() would be
# wrong for ssid -> scanSSID). Used by server/plugin.py to auto-resolve a
# dedicated field's mapped_to_column when a plugin's database_column_definitions
# entry doesn't declare one explicitly (these names are unambiguous -
# unlike helpVal1-4, "presence" always means scanPresence for every plugin that
# uses it). The same names are the columns that hold these values in
# Plugins_Objects, Plugins_Events and Plugins_History.
SCAN_FIELDS_TO_CURRENTSCAN_COLUMN = {f.name: f.metadata["column"] for f in fields(ScanFields)}

# Column names of the eighteen ScanFields values in the Plugins_Objects,
# Plugins_Events and Plugins_History tables, in SCAN_FIELDS_NAMES order.
SCAN_FIELDS_DB_COLUMNS = tuple(SCAN_FIELDS_TO_CURRENTSCAN_COLUMN.values())


def scan_values_from_columns(columns):
    """Return the scan values of a 9/13/27/31-column result row, padded with "null" to every ScanFields attribute.

    A shorter row (an older plugin, or one without dedicated fields) carries
    fewer scan values; the rest read as "not supplied".
    """
    scan_values = list(columns[RESULT_HELP_COLUMNS:])
    return scan_values + ["null"] * (len(SCAN_FIELDS_NAMES) - len(scan_values))


def _serialize_scan_field(name, value):
    """Serialize one ScanFields attribute to its wire-format string.

    None (omitted) becomes the literal "null" sentinel for every attribute.
    The boolean-shaped attributes must emit "1"/"0" (matching CurrentScan's
    CHECK (col IN (0, 1)) constraints) - never str(bool), which
    would produce "True"/"False" and fail that constraint outright.
    """
    if value is None:
        return "null"
    if name in SCAN_FIELDS_BOOLEAN_NAMES:
        return "1" if value else "0"
    return sanitize_plugin_result_value(value)


# -------------------------------------------------------------------
class Plugin_Object:
    """
    Plugin_Object class to manage one object introduced by the plugin.
    An object typically is a device but could also be a website or something
    else that is monitored by the plugin.
    """

    def __init__(
        self,
        primaryId="",
        secondaryId="",
        watched1="",
        watched2="",
        watched3="",
        watched4="",
        extra="",
        foreignKey="",
        helpVal1="",
        helpVal2="",
        helpVal3="",
        helpVal4="",
        scan_fields: Optional[ScanFields] = None,
    ):
        """Hold one plugin result row; helpVal*/watched* keep a real 0/False, and scan_fields (if given) adds the dedicated scan columns."""
        self.pluginPref = ""
        self.primaryId = primaryId
        self.secondaryId = secondaryId
        self.created = timeNowUTC()
        self.changed = ""
        self.watched1 = watched1
        self.watched2 = watched2
        self.watched3 = watched3
        self.watched4 = watched4
        self.status = ""
        self.extra = extra
        self.userData = ""
        self.foreignKey = foreignKey
        # `is not None` (not `or`) so a real 0/False passed by a plugin
        # survives - only an actually-omitted value (None) falls back to the
        # empty-string default. See docs/PLUGINS_DEV_DATA_CONTRACT.md.
        self.helpVal1 = helpVal1 if helpVal1 is not None else ""
        self.helpVal2 = helpVal2 if helpVal2 is not None else ""
        self.helpVal3 = helpVal3 if helpVal3 is not None else ""
        self.helpVal4 = helpVal4 if helpVal4 is not None else ""
        # None (the default) means "no dedicated fields at all" -> 13-column
        # wire line, unchanged from today. Any ScanFields instance (even one
        # with every attribute left at its own default None) means "emit all
        # eighteen on the wire" -> 31-column line, matching the data
        # contract's existing all-or-nothing convention for optional columns.
        self.scan_fields = scan_fields

    def write(self):
        """
        Write the object details as a string in the
        format required to write the result file.
        """
        values = [
            sanitize_plugin_result_value(value)
            for value in (
                self.primaryId,
                self.secondaryId,
                self.created,
                self.watched1,
                self.watched2,
                self.watched3,
                self.watched4,
                self.extra,
                self.foreignKey,
                self.helpVal1,
                self.helpVal2,
                self.helpVal3,
                self.helpVal4
            )
        ]
        if self.scan_fields is not None:
            values.extend(
                _serialize_scan_field(name, getattr(self.scan_fields, name))
                for name in SCAN_FIELDS_NAMES
            )
        line = "|".join(str(v) for v in values) + "\n"
        return line


class Plugin_Objects:
    """
    Plugin_Objects is the class that manages and holds all the objects created by the plugin.
    It contains a list of Plugin_Object instances.
    And can write the required result file.
    """

    def __init__(self, result_file):
        self.result_file = result_file
        self.objects = []

    def add_object(
        self,
        primaryId="",
        secondaryId="",
        watched1="",
        watched2="",
        watched3="",
        watched4="",
        extra="",
        foreignKey="",
        helpVal1="",
        helpVal2="",
        helpVal3="",
        helpVal4="",
        scan_fields: Optional[ScanFields] = None,
    ):
        self.objects.append(
            Plugin_Object(
                primaryId,
                secondaryId,
                watched1,
                watched2,
                watched3,
                watched4,
                extra,
                foreignKey,
                helpVal1,
                helpVal2,
                helpVal3,
                helpVal4,
                scan_fields,
            )
        )

    def write_result_file(self):
        with open(self.result_file, mode="w") as fp:
            for obj in self.objects:
                fp.write(obj.write())

    def __add__(self, other):
        if isinstance(other, Plugin_Objects):
            new_objects = self.objects + other.objects
            new_result_file = self.result_file  # You might want to adjust this
            new_instance = Plugin_Objects(new_result_file)
            new_instance.objects = new_objects
            return new_instance
        else:
            raise TypeError("Unsupported operand type for +")

    def __len__(self):
        return len(self.objects)
