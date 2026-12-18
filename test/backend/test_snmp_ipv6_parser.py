"""Regression tests for the numeric SNMP IPv6 neighbour parser."""
import ast
import getopt
import ipaddress
from pathlib import Path
import re
import unittest


def load_helpers():
    # Load the pure parser without initializing the application's runtime.
    path = Path(__file__).resolve().parents[2] / "server/plugins/snmp_discovery/script.py"
    tree = ast.parse(path.read_text())
    nodes = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in ("parse_ipv6_neighbour", "get_router_address")
        or isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "IPV6_PREFIX" for t in node.targets
        )
    ]
    namespace = {
        "ipaddress": ipaddress,
        "getopt": getopt,
        "re": re,
        "normalize_mac": lambda mac: ":".join(p.lower().zfill(2) for p in mac.split(":")),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace["parse_ipv6_neighbour"], namespace["get_router_address"]


parse, get_router_address = load_helpers()


def row(address, mac="02:ab:c:d:ef:01", mac_format="STRING"):
    octets = ".".join(str(b) for b in ipaddress.IPv6Address(address).packed)
    return f".1.3.6.1.2.1.4.35.1.4.19.2.16.{octets} = {mac_format}: {mac}"


class TestIPv6Neighbours(unittest.TestCase):
    def test_global_and_ula(self):
        for ip in ("2001:db8::9", "fd00::9"):
            self.assertEqual(parse(row(ip)), ("02:ab:0c:0d:ef:01", ip))

    def test_hex_string_and_colon_format_match(self):
        for mac in ("02 AB 0C 0D EF 01", "02 ab 0c 0d ef 01", "02  AB\t0C 0D EF 01 "):
            with self.subTest(mac=mac):
                self.assertEqual(parse(row("2001:db8::1", mac, "Hex-STRING")),
                                 parse(row("2001:db8::1")))

    def test_invalid_hex_string_mac(self):
        for mac in ("", "00 00 00 00 00 00", "ff ff ff ff ff ff",
                    "01 00 00 00 00 01", "02 AB 0C 0D EF", "02 AB 0C 0D EF 01 02",
                    "02 AB C D EF 01", "02 AB GG 0D EF 01", "02:AB:0C:0D:EF:01"):
            with self.subTest(mac=mac):
                self.assertIsNone(parse(row("2001:db8::1", mac, "Hex-STRING")))

    def test_hex_string_excluded_addresses(self):
        for ip in ("fe80::1", "ff02::1", "::", "::1"):
            self.assertIsNone(parse(row(ip, "02 AB 0C 0D EF 01", "Hex-STRING")))

    def test_excluded_addresses(self):
        for ip in ("fe80::1", "ff02::1", "::", "::1"):
            self.assertIsNone(parse(row(ip)))

    def test_invalid_mac(self):
        for mac in ("", "00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff", "02:abc:00:00:00:01"):
            self.assertIsNone(parse(row("2001:db8::1", mac)))

    def test_invalid_index_and_ipv4(self):
        self.assertIsNone(parse(".1.3.6.1.2.1.4.35.1.4.19.2.16.256.0 = STRING: 02:ab:cd:ef:00:01"))
        self.assertIsNone(parse(".1.3.6.1.2.1.4.35.1.4.19.1.4.192.0.2.1 = STRING: 02:ab:cd:ef:00:01"))
        self.assertIsNone(parse("No more variables left in this MIB View"))

    def test_multiple_addresses_for_same_mac(self):
        first = parse(row("2001:db8::1"))
        second = parse(row("2001:db8::2"))
        self.assertEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])


class TestRouterAddress(unittest.TestCase):
    def test_documented_commands(self):
        for command, expected in (
            ("snmpwalk -v 2c -c public -OXsq 192.0.2.1 .1.3.6.1.2.1.3.1.1.2", "192.0.2.1"),
            ("snmpwalk -v3 -l authPriv -On 192.0.2.1 .1.3.6.1.2.1.4.35.1.4", "192.0.2.1"),
            ("snmpwalk -v3 -l authPriv -On 192.0.2.1", "192.0.2.1"),
            ("snmpwalk -v3 -l authPriv -u tester -a SHA -A secret -x AES -X secret -On router.example IP-MIB::ipNetToMediaPhysAddress", "router.example"),
            ("snmpwalk -v3 -l authPriv -t 3 udp6:[2001:db8::1] .1.3.6", "udp6:[2001:db8::1]"),
        ):
            with self.subTest(command=command):
                self.assertEqual(get_router_address(command.split()), expected)

    def test_missing_router_or_unknown_option_is_not_guessed(self):
        for command in ("snmpwalk -v3 -u tester", "snmpwalk --unknown secret router.example"):
            self.assertEqual(get_router_address(command.split()), "")
