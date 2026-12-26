"""
Tests for the IEEE OUI vendor database update: the shell script
(install/production-filesystem/services/scripts/update_vendors.sh) and the
VNDRPDT plugin (server/plugins/vendor_update/script.py) that invokes it.

    pytest test/plugins/test_vendor_update.py -v
"""

import importlib.util
import os
import stat
import subprocess
import sys
import types
from unittest.mock import MagicMock

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PRODUCTION_FS = os.path.join(REPO_ROOT, "install", "production-filesystem")
UPDATE_SCRIPT = os.path.join(PRODUCTION_FS, "services", "scripts", "update_vendors.sh")
PLUGIN_SCRIPT = os.path.join(REPO_ROOT, "server", "plugins", "vendor_update", "script.py")

FAKE_CURL = """#!/bin/sh
echo "$@" > "$FAKE_CURL_ARGS"
out=""
while [ $# -gt 0 ]; do
    case "$1" in
        -o|--output) out="$2"; shift ;;
    esac
    shift
done
if [ -n "$FAKE_CURL_FAIL" ]; then
    echo "curl: (35) SSL connect error" >&2
    exit 35
fi
cat "$FAKE_CURL_BODY" > "$out"
"""


def _load_plugin_module():
    """Import the VNDRPDT plugin script with NetAlertX modules stubbed, then restore sys.modules."""
    stubs = {
        "pytz": types.SimpleNamespace(timezone=lambda tz: tz),
        "conf": types.SimpleNamespace(tz=None),
        "const": types.SimpleNamespace(logPath="/tmp/log", applicationPath="/app", NULL_EQUIVALENTS_SQL="''"),
        "plugin_helper": types.SimpleNamespace(Plugin_Objects=MagicMock, handleEmpty=lambda v: v),
        "logger": types.SimpleNamespace(mylog=lambda *a: None, Logger=MagicMock),
        "helper": types.SimpleNamespace(get_setting_value=lambda k, default="": "UTC"),
        "scan": types.ModuleType("scan"),
        "scan.device_handling": types.SimpleNamespace(query_MAC_vendor=lambda mac: -1),
        "database": types.SimpleNamespace(get_temp_db_connection=MagicMock),
    }
    missing = object()
    saved = {name: sys.modules.get(name, missing) for name in stubs}
    saved_path = list(sys.path)
    try:
        sys.modules.update(stubs)
        spec = importlib.util.spec_from_file_location("vendor_update_script_under_test", PLUGIN_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for name, original in saved.items():
            if original is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
        sys.path[:] = saved_path
    return module


@pytest.fixture
def run_env(tmp_path):
    """Build a sandbox with a fake curl on PATH and return (env, run_tmp, args_file, body_file)."""
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    curl = stub_dir / "curl"
    curl.write_text(FAKE_CURL)
    curl.chmod(curl.stat().st_mode | stat.S_IXUSR)

    run_tmp = tmp_path / "run_tmp"
    run_tmp.mkdir()

    body = tmp_path / "oui_body.txt"
    body.write_text("".join(f"{i:06X}     (base 16)\t\tVENDOR {i}\n" for i in range(1500)))

    args_file = tmp_path / "curl_args.txt"
    env = dict(os.environ)
    env.update({
        "PATH": f"{stub_dir}:{os.environ['PATH']}",
        "SYSTEM_SERVICES_RUN_TMP": str(run_tmp),
        "FAKE_CURL_ARGS": str(args_file),
        "FAKE_CURL_BODY": str(body),
    })
    env.pop("FAKE_CURL_FAIL", None)
    return env, run_tmp, args_file


def _run_script(env):
    return subprocess.run(["bash", UPDATE_SCRIPT], env=env, capture_output=True, text=True, timeout=60)


def test_script_downloads_with_curl_and_retries_all_errors(run_env):
    """A successful run goes through curl with retry flags (incl. TLS-handshake resets) and writes the DB."""
    env, run_tmp, args_file = run_env

    result = _run_script(env)

    assert result.returncode == 0, result.stderr
    assert args_file.exists(), "update_vendors.sh did not invoke curl"
    args = args_file.read_text()
    for flag in ("--fail", "--retry ", "--retry-all-errors", "--connect-timeout", "--max-time"):
        assert flag in args, f"curl invocation missing {flag}: {args}"
    assert (run_tmp / "ieee-oui.txt").exists()
    assert len((run_tmp / "ieee-oui.txt").read_text().splitlines()) >= 1000


def test_script_failure_surfaces_curl_error_and_preserves_existing_db(run_env):
    """A failed download exits non-zero, keeps stderr visible, leaves the old DB intact, and cleans up temp files."""
    env, run_tmp, _ = run_env
    existing = run_tmp / "ieee-oui.txt"
    existing.write_text("previous good database\n")
    env["FAKE_CURL_FAIL"] = "1"

    result = _run_script(env)

    assert result.returncode != 0
    assert "SSL connect error" in result.stderr
    assert existing.read_text() == "previous good database\n"
    assert sorted(p.name for p in run_tmp.iterdir()) == ["ieee-oui.txt"]


BARE_METAL_INSTALLERS = [
    os.path.join("install", "proxmox", "proxmox-install-netalertx.sh"),
    os.path.join("install", "ubuntu24", "install.sh"),
    os.path.join("install", "debian12", "start.debian12.sh"),
]


@pytest.mark.parametrize("installer_path", BARE_METAL_INSTALLERS)
def test_single_update_vendors_script_used_by_bare_metal_installers(installer_path):
    """There is one update_vendors.sh; every bare-metal installer runs it, writing to the arp-scan OUI_FILE directory."""
    assert not os.path.exists(os.path.join(REPO_ROOT, "back", "update_vendors.sh"))

    with open(os.path.join(REPO_ROOT, installer_path)) as f:
        installer = f.read()

    assert "back/update_vendors.sh" not in installer
    assert "${SYSTEM_SERVICES}/update_vendors.sh" not in installer
    assert "install/production-filesystem/services/scripts/update_vendors.sh" in installer
    assert 'SYSTEM_SERVICES_RUN_TMP="$(dirname "$OUI_FILE")"' in installer


def test_plugin_runs_the_real_update_script_with_a_timeout(monkeypatch):
    """The plugin must point at the script that ships in the image and bound the subprocess with a timeout."""
    plugin = _load_plugin_module()
    monkeypatch.delenv("SYSTEM_SERVICES_SCRIPTS", raising=False)
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(plugin.subprocess, "run", fake_run)

    plugin.update_vendor_database()

    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[0] == "bash"
    assert args[1] == "/services/scripts/update_vendors.sh"
    assert os.path.isfile(os.path.join(PRODUCTION_FS, args[1].lstrip("/")))
    assert kwargs.get("timeout"), "subprocess call needs an explicit timeout"


def test_plugin_script_path_honours_system_services_scripts_env(monkeypatch):
    """SYSTEM_SERVICES_SCRIPTS (set by the Dockerfiles) overrides the default scripts directory."""
    plugin = _load_plugin_module()
    monkeypatch.setenv("SYSTEM_SERVICES_SCRIPTS", "/custom/scripts")
    calls = []
    monkeypatch.setattr(
        plugin.subprocess, "run",
        lambda args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0, "", ""),
    )

    plugin.update_vendor_database()

    assert calls[0][1] == "/custom/scripts/update_vendors.sh"


@pytest.mark.parametrize("failure", [
    subprocess.CalledProcessError(1, ["bash"], output="", stderr="curl: (35) SSL connect error"),
    subprocess.TimeoutExpired(["bash"], 540),
])
def test_plugin_logs_update_failure_at_default_log_level(monkeypatch, failure):
    """A failed or timed-out update is logged at 'minimal' (visible by default) and does not raise."""
    plugin = _load_plugin_module()
    logged = []
    monkeypatch.setattr(plugin, "mylog", lambda level, msgs: logged.append((level, msgs)))

    def fake_run(args, **kwargs):
        raise failure

    monkeypatch.setattr(plugin.subprocess, "run", fake_run)

    plugin.update_vendor_database()

    failures = [(level, msgs) for level, msgs in logged if "FAILED" in str(msgs)]
    assert failures, "failure was not logged"
    assert all(level == "minimal" for level, _ in failures)
