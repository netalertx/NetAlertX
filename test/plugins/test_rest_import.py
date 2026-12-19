"""
Tests for the REST Import plugin (rest_import.py).

Module-level side effects (get_setting_value, Logger, Plugin_Objects,
conf.tz) are patched before import to prevent live config reads,
log file creation, or network calls during tests.
"""

import sys
import os
from unittest.mock import patch, MagicMock

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
_SERVER = os.path.join(_ROOT, 'server')
_PLUGINS = os.path.join(_ROOT, 'server', 'plugins')
_PLUGIN_DIR = os.path.join(_ROOT, 'server', 'plugins', 'rest_import')

for _p in [_ROOT, _SERVER, _PLUGINS, _PLUGIN_DIR]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ---------------------------------------------------------------------------
# Import module with side effects patched
# ---------------------------------------------------------------------------
# Unlike sibling test files that fake these dependencies via sys.modules
# stubs, this file needs them genuinely importable so patch() can target
# real attributes on them - which means a real, successful import of
# helper/logger/plugin_helper/const/conf lands in sys.modules as a side
# effect, for real, not a fake. If any of that (or rest_import itself)
# fails - e.g. plugin_helper.py's own module-level read_config_file()
# raising FileNotFoundError when there's no real /data/config/app.conf,
# as in a sandbox with no live config - the dependency modules that DID
# finish importing before the failure stay in sys.modules (Python only
# drops the module that actually raised, not its already-completed
# imports). Left unattended, that's real (not stub) modules sitting in
# sys.modules for the rest of the test session - a later file's own
# `if name not in sys.modules` stub guard (see
# test/plugins/test_pushsafer.py and others) then treats them as
# "already present" and silently skips stubbing, reusing these real,
# unpatched modules instead of its own intended fake. Snapshotting
# sys.modules before and diffing after - success or failure, via
# finally - undoes every side effect regardless of what got pulled in,
# without having to hand-enumerate the whole dependency tree by name.
#
# string_to_fake_mac is imported inside this same try block, before the
# cleanup pops things back out - `from module import name` binds a local
# reference independent of sys.modules, so capturing it here first means
# the later pop doesn't affect this file's own use of it.
_modules_before_import = set(sys.modules.keys())
try:
    with patch('helper.get_setting_value', return_value='UTC'), \
         patch('logger.Logger'), \
         patch('plugin_helper.Plugin_Objects'):
        import rest_import  # noqa: E402

    from utils.crypto_utils import string_to_fake_mac  # noqa: E402
finally:
    for _name in set(sys.modules.keys()) - _modules_before_import:
        sys.modules.pop(_name, None)


# ---------------------------------------------------------------------------
# build_headers
# ---------------------------------------------------------------------------

class TestBuildHeaders:
    def test_empty_string_returns_empty_dict(self):
        assert rest_import.build_headers('') == {}

    def test_none_returns_empty_dict(self):
        assert rest_import.build_headers(None) == {}

    def test_single_header(self):
        result = rest_import.build_headers('Accept: application/json')
        assert result == {'Accept': 'application/json'}

    def test_multiple_headers(self):
        raw = 'Accept: application/json\nX-API-Key: abc123'
        result = rest_import.build_headers(raw)
        assert result == {'Accept': 'application/json', 'X-API-Key': 'abc123'}

    def test_value_with_colon_preserved(self):
        result = rest_import.build_headers('Authorization: Bearer tok:en')
        assert result == {'Authorization': 'Bearer tok:en'}

    def test_malformed_line_without_colon_is_skipped(self):
        result = rest_import.build_headers('nocolonhere\nValid: yes')
        assert result == {'Valid': 'yes'}

    def test_blank_lines_skipped(self):
        result = rest_import.build_headers('\n  \nAccept: text/plain\n')
        assert result == {'Accept': 'text/plain'}


# ---------------------------------------------------------------------------
# resolve_path
# ---------------------------------------------------------------------------

class TestResolvePath:
    def test_empty_path_with_list_response(self):
        data = [{'mac': 'AA:BB:CC:DD:EE:FF'}]
        result = rest_import.resolve_path('test', data, '')
        assert result == data

    def test_flat_key(self):
        data = {'rows': [{'mac': 'AA:BB:CC:DD:EE:FF'}]}
        result = rest_import.resolve_path('test', data, 'rows')
        assert result == data['rows']

    def test_dot_notation(self):
        data = {'data': {'devices': [{'mac': 'AA:BB:CC:DD:EE:FF'}]}}
        result = rest_import.resolve_path('test', data, 'data.devices')
        assert result == data['data']['devices']

    def test_missing_path_returns_none(self):
        data = {'rows': []}
        result = rest_import.resolve_path('test', data, 'missing.key')
        assert result is None

    def test_path_points_to_non_list_returns_none(self):
        data = {'rows': {'not': 'a list'}}
        result = rest_import.resolve_path('test', data, 'rows')
        assert result is None

    def test_empty_path_non_list_response_returns_none(self):
        result = rest_import.resolve_path('test', {'key': 'value'}, '')
        assert result is None


# ---------------------------------------------------------------------------
# validate_mac
# ---------------------------------------------------------------------------

class TestValidateMac:
    def test_colon_separated_valid(self):
        mac = rest_import.validate_mac('AA:BB:CC:DD:EE:FF')
        assert mac is not None

    def test_dash_separated_valid(self):
        mac = rest_import.validate_mac('AA-BB-CC-DD-EE-FF')
        assert mac is not None

    def test_bare_hex_valid(self):
        mac = rest_import.validate_mac('AABBCCDDEEFF')
        assert mac is not None

    def test_invalid_string_returns_none(self):
        assert rest_import.validate_mac('not-a-mac') is None

    def test_empty_returns_none(self):
        assert rest_import.validate_mac('') is None

    def test_placeholder_unknown_returns_none(self):
        assert rest_import.validate_mac('unknown') is None

    def test_placeholder_star_returns_none(self):
        assert rest_import.validate_mac('*') is None

    def test_null_string_returns_none(self):
        assert rest_import.validate_mac('null') is None


# ---------------------------------------------------------------------------
# map_record
# ---------------------------------------------------------------------------

class TestMapRecord:
    def _cfg(self, mac_field='hwaddr', ip_field='address', fake_mac=False, **extra):
        cfg = {
            'RSTIMPRT_scanMac': mac_field,
            'RSTIMPRT_scanLastIP': ip_field,
            'RSTIMPRT_scanName': 'hostname',
            'RSTIMPRT_scanVendor': '',
            'RSTIMPRT_scanSSID': '',
            'RSTIMPRT_scanType': '',
            'RSTIMPRT_scanParentMAC': '',
            'RSTIMPRT_scanParentPort': '',
            'RSTIMPRT_scanSite': '',
            'RSTIMPRT_scanVlan': '',
            'RSTIMPRT_fake_mac': fake_mac,
        }
        cfg.update(extra)
        return cfg

    def test_valid_record_returns_dict(self):
        record = {'hwaddr': 'AA:BB:CC:DD:EE:FF', 'address': '192.168.1.10', 'hostname': 'mydevice'}
        cfg = self._cfg()
        result = rest_import.map_record('test', 0, record, cfg, 'hwaddr', 'address', False)
        assert result is not None
        assert result['ip'] == '192.168.1.10'
        assert result['name'] == 'mydevice'

    def test_invalid_mac_without_fake_mac_returns_none(self):
        record = {'hwaddr': 'not-a-mac', 'address': '192.168.1.10'}
        cfg = self._cfg()
        result = rest_import.map_record('test', 0, record, cfg, 'hwaddr', 'address', False)
        assert result is None

    def test_missing_mac_with_fake_mac_enabled_generates_mac(self):
        record = {'address': '192.168.1.50', 'hostname': 'server01'}
        cfg = self._cfg(mac_field='', fake_mac=True)
        result = rest_import.map_record('test', 0, record, cfg, '', 'address', True)
        assert result is not None
        expected_mac = string_to_fake_mac('192.168.1.50')
        assert result['mac'] == expected_mac

    def test_fake_mac_enabled_but_no_ip_returns_none(self):
        record = {'hostname': 'noip'}
        cfg = self._cfg(mac_field='', ip_field='', fake_mac=True)
        result = rest_import.map_record('test', 0, record, cfg, '', '', True)
        assert result is None

    def test_optional_fields_default_to_empty_when_not_configured(self):
        record = {'hwaddr': 'AA:BB:CC:DD:EE:FF', 'address': '10.0.0.1'}
        cfg = self._cfg()
        result = rest_import.map_record('test', 0, record, cfg, 'hwaddr', 'address', False)
        assert result is not None
        assert result['vendor'] == ''
        assert result['ssid'] == ''
        assert result['vlan'] == ''

    def test_valid_mac_takes_precedence_over_fake_mac_setting(self):
        record = {'hwaddr': 'AA:BB:CC:DD:EE:FF', 'address': '192.168.1.10'}
        cfg = self._cfg(fake_mac=True)
        result = rest_import.map_record('test', 0, record, cfg, 'hwaddr', 'address', True)
        assert result is not None
        # Should use the real MAC, not a fake one
        assert not result['mac'].startswith('fa:ce:')


# ---------------------------------------------------------------------------
# build_auth
# ---------------------------------------------------------------------------

class TestBuildAuth:
    def test_none_auth_returns_none(self):
        headers = {}
        auth = rest_import.build_auth('none', 'user', 'pass', 'token', headers)
        assert auth is None

    def test_basic_auth_returns_tuple(self):
        headers = {}
        auth = rest_import.build_auth('basic', 'myuser', 'mypass', '', headers)
        assert auth == ('myuser', 'mypass')

    def test_bearer_auth_injects_header(self):
        headers = {}
        auth = rest_import.build_auth('bearer', '', '', 'mytoken', headers)
        assert auth is None
        assert headers.get('Authorization') == 'Bearer mytoken'

    def test_basic_auth_without_username_returns_none(self):
        headers = {}
        auth = rest_import.build_auth('basic', '', 'pass', '', headers)
        assert auth is None

    def test_bearer_without_token_does_not_inject_header(self):
        headers = {}
        rest_import.build_auth('bearer', '', '', '', headers)
        assert 'Authorization' not in headers


# ---------------------------------------------------------------------------
# fetch_import_rows - per-import "Counts as present" / "Creates new devices"
# ---------------------------------------------------------------------------
# rest_import already commits all four watchedValue and all four helpVal
# slots (name/vendor/ssid/type, parentMAC/parentPort/site/vlan) - the
# motivating real-world case for dedicated ScanFields fields, since there is
# no generic slot left to add a fifth mapped value to.

class TestFetchImportRows:
    def _rows(self, monkeypatch, cfg_overrides):
        cfg = {
            'RSTIMPRT_name': 'test',
            'RSTIMPRT_url': 'https://example.test/api',
            'RSTIMPRT_method': 'GET',
            'RSTIMPRT_device_path': '',
            'RSTIMPRT_scanMac': 'mac',
            'RSTIMPRT_scanLastIP': 'ip',
        }
        cfg.update(cfg_overrides)

        fake_response = MagicMock()
        fake_response.json.return_value = [{'mac': 'aa:bb:cc:dd:ee:ff', 'ip': '10.0.0.5'}]
        monkeypatch.setattr(rest_import, 'make_request', lambda *a, **kw: fake_response)

        rows = rest_import.fetch_import_rows(cfg)
        assert len(rows) == 1
        return rows[0]

    def test_defaults_to_present_and_creates_device_when_unset(self, monkeypatch):
        """Backward compatibility: an import saved before these settings existed
        (no RSTIMPRT_counts_as_present/RSTIMPRT_creates_device keys at all) must
        behave exactly as today - both default to True."""
        row = self._rows(monkeypatch, {})
        assert row['presence'] is True
        assert row['creates_device'] is True

    def test_counts_as_present_disabled(self, monkeypatch):
        row = self._rows(monkeypatch, {'RSTIMPRT_counts_as_present': False})
        assert row['presence'] is False
        assert row['creates_device'] is True

    def test_creates_device_disabled(self, monkeypatch):
        row = self._rows(monkeypatch, {'RSTIMPRT_creates_device': False})
        assert row['presence'] is True
        assert row['creates_device'] is False

    def test_both_disabled_for_pure_enrichment_import(self, monkeypatch):
        """The exact scenario reported: an identity/inventory source (e.g. DHCP
        lease records) that should update known devices without asserting
        presence or ever originating a new one."""
        row = self._rows(
            monkeypatch,
            {'RSTIMPRT_counts_as_present': False, 'RSTIMPRT_creates_device': False},
        )
        assert row['presence'] is False
        assert row['creates_device'] is False

    def test_multiple_records_share_import_level_flags(self, monkeypatch):
        """Every record from one import carries that import's own flags -
        not rebuilt or varied per record."""
        fake_response = MagicMock()
        fake_response.json.return_value = [
            {'mac': 'aa:bb:cc:dd:ee:01', 'ip': '10.0.0.1'},
            {'mac': 'aa:bb:cc:dd:ee:02', 'ip': '10.0.0.2'},
        ]
        monkeypatch.setattr(rest_import, 'make_request', lambda *a, **kw: fake_response)
        cfg = {
            'RSTIMPRT_name': 'test',
            'RSTIMPRT_url': 'https://example.test/api',
            'RSTIMPRT_method': 'GET',
            'RSTIMPRT_device_path': '',
            'RSTIMPRT_scanMac': 'mac',
            'RSTIMPRT_scanLastIP': 'ip',
            'RSTIMPRT_counts_as_present': False,
        }

        rows = rest_import.fetch_import_rows(cfg)

        assert len(rows) == 2
        assert all(row['presence'] is False for row in rows)
        assert all(row['creates_device'] is True for row in rows)


# ---------------------------------------------------------------------------
# reconcile_scan_fields - merging presence/createsDevice across every
# configured import's rows for the same (mac, ip), before any row reaches
# plugin_objects.
# ---------------------------------------------------------------------------

class TestReconcileScanFields:
    def test_single_row_keeps_its_own_flags(self):
        rows = [{'mac': 'aa', 'ip': '1.1.1.1', 'presence': False, 'creates_device': True}]
        result = rest_import.reconcile_scan_fields(rows)
        assert result[('aa', '1.1.1.1')].presence is False
        assert result[('aa', '1.1.1.1')].createsDevice is True

    def test_two_rows_same_key_merge_via_most_permissive_wins(self):
        """The actual reported risk: one import says enrichment-only (both
        False), another says real discovery (both True) for the exact same
        device - the merged value must be the permissive one, matching the
        same precedence CurrentScan already applies across different
        plugins, applied here before this plugin's own rows can collide."""
        rows = [
            {'mac': 'aa', 'ip': '1.1.1.1', 'presence': False, 'creates_device': False},
            {'mac': 'aa', 'ip': '1.1.1.1', 'presence': True, 'creates_device': True},
        ]
        result = rest_import.reconcile_scan_fields(rows)
        assert result[('aa', '1.1.1.1')].presence is True
        assert result[('aa', '1.1.1.1')].createsDevice is True

    def test_two_rows_same_key_both_false_stays_false(self):
        rows = [
            {'mac': 'aa', 'ip': '1.1.1.1', 'presence': False, 'creates_device': False},
            {'mac': 'aa', 'ip': '1.1.1.1', 'presence': False, 'creates_device': False},
        ]
        result = rest_import.reconcile_scan_fields(rows)
        assert result[('aa', '1.1.1.1')].presence is False
        assert result[('aa', '1.1.1.1')].createsDevice is False

    def test_different_keys_stay_independent(self):
        rows = [
            {'mac': 'aa', 'ip': '1.1.1.1', 'presence': False, 'creates_device': False},
            {'mac': 'bb', 'ip': '2.2.2.2', 'presence': True, 'creates_device': True},
        ]
        result = rest_import.reconcile_scan_fields(rows)
        assert result[('aa', '1.1.1.1')].presence is False
        assert result[('bb', '2.2.2.2')].presence is True

    def test_empty_rows_returns_empty_dict(self):
        assert rest_import.reconcile_scan_fields([]) == {}


# ---------------------------------------------------------------------------
# main() - end-to-end: reconciliation actually happens across imports
# before plugin_objects.add_object() is ever called.
# ---------------------------------------------------------------------------

class TestMainCrossImportReconciliation:
    def test_two_imports_same_device_conflicting_flags_both_rows_get_most_permissive(self, monkeypatch):
        fake_plugin_objects = MagicMock()
        monkeypatch.setattr(rest_import, 'Plugin_Objects', lambda *a, **kw: fake_plugin_objects)
        monkeypatch.setattr(
            rest_import, 'get_setting_value',
            lambda k: ['raw_a', 'raw_b'] if k == 'RSTIMPRT_imports' else None,
        )

        decoded = {'raw_a': {'RSTIMPRT_name': 'enrichment'}, 'raw_b': {'RSTIMPRT_name': 'discovery'}}
        monkeypatch.setattr(rest_import, 'decode_settings_base64', lambda raw: decoded[raw])

        base_row = {
            'mac': 'aa:bb:cc:dd:ee:ff', 'ip': '10.0.0.5', 'name': '', 'vendor': '', 'ssid': '',
            'dev_type': '', 'parent_mac': '', 'parent_port': '', 'site': '', 'vlan': '',
        }
        row_enrichment = dict(base_row, presence=False, creates_device=False)
        row_discovery = dict(base_row, presence=True, creates_device=True)

        def fake_fetch(cfg):
            return [row_enrichment] if cfg['RSTIMPRT_name'] == 'enrichment' else [row_discovery]

        monkeypatch.setattr(rest_import, 'fetch_import_rows', fake_fetch)

        rest_import.main()

        assert fake_plugin_objects.add_object.call_count == 2
        for call in fake_plugin_objects.add_object.call_args_list:
            scan_fields = call.kwargs['scan_fields']
            assert scan_fields.presence is True, (
                "the enrichment-only import's row must still carry the "
                "discovery import's permissive presence claim"
            )
            assert scan_fields.createsDevice is True
