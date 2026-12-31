"""
NetAlertX app.conf String Escaping Tests

Dispatches the real front/php/server/util.php savesettings path through the PHP
CLI against a temporary config directory, then checks that the generated
app.conf compiles without warnings and parses back to the typed values (with '
mapped to {s-quote}) for both scalar string and array string settings.

License: GNU GPLv3
"""

import json
import os
import shutil
import stat
import subprocess
import tempfile
import warnings
from contextlib import contextmanager
from pathlib import Path

import pytest

FRONT_DIR = Path(__file__).resolve().parents[2] / "front"
PHP_BIN = shutil.which("php") or shutil.which("php83")

pytestmark = pytest.mark.skipif(PHP_BIN is None, reason="PHP CLI (php or php83) not available")

# Stands in for the web request: reads {"front": ..., "settings": [...]} from stdin,
# satisfies security.php's request-only dependencies and lets util.php dispatch savesettings.
# util.php only reads function/settings from $_POST (not $_REQUEST) and requires a matching
# csrf_token - seed $_SESSION directly (same PHP process, so security.php's session_start()
# just resumes it) rather than $_REQUEST, to mirror a real authenticated POST.
PHP_RUNNER = (
    '$in = json_decode(stream_get_contents(STDIN), true);'
    'if (!function_exists("apache_request_headers")) { function apache_request_headers() { return []; } }'
    '$_SERVER["DOCUMENT_ROOT"] = $in["front"];'
    '$_SERVER["HTTP_HOST"] = "localhost";'
    '$_SERVER["REQUEST_URI"] = "/php/server/util.php";'
    'session_start();'
    '$_SESSION["csrf_token"] = "test-harness-csrf-token";'
    '$_POST = ["function" => "savesettings", "csrf_token" => "test-harness-csrf-token", '
    '"settings" => json_encode($in["settings"])];'
    'require $in["front"] . "/php/server/util.php";'
)

# Minimal app.conf that lets globals.php and security.php load without a password prompt.
SEED_APP_CONF = "TIMEZONE='UTC'\nSETPWD_enable_password=False\n"

CASES = {
    "ordinary_text": "hello world",
    "doc_regex": r"192\.0\.2\..*",
    "consecutive_backslashes": r"a\\b",
    "backslashes_only": "\\" * 3,
    "trailing_backslash": "trail" + "\\",
    "existing_s_quote": "x{s-quote}y",
    "literal_single_quote": "it's",
    "regex_with_quote": r"\d+\s*'",
    "backslash_before_quote": r"a\'b",
}


def scalar_key(case_id):
    """Return the app.conf key used for the scalar string setting of a case."""
    return f"S_{case_id.upper()}"


def array_key(case_id):
    """Return the app.conf key used for the array string setting of a case."""
    return f"A_{case_id.upper()}"


def _set_type_descriptor(data_type):
    """Return a minimal, valid setType JSON string for data_type - enough shape
    for loadSettingsSchema()'s own parsing, not a full real descriptor."""
    return json.dumps({"dataType": data_type, "elements": [{"elementType": "input", "elementOptions": [], "transformers": []}]})


def save_settings(root, settings, schema_overrides=None, omit_from_schema=None, schema_unavailable=False, raw_descriptor_overrides=None):
    """Run util.php saveSettings() for settings under root and return its output and the app.conf source.

    Writes a minimal table_settings.json into the api directory first,
    derived from `settings` itself (each submitted key trusted as its own
    registered type) unless overridden - lets every existing caller of this
    helper keep passing unchanged while a test can force a schema/submission
    mismatch (schema_overrides), a genuinely unregistered key
    (omit_from_schema), or a missing schema file entirely
    (schema_unavailable) to simulate the cases loadSettingsSchema()/
    validateSettingsAgainstSchema() must reject. raw_descriptor_overrides
    replaces a key's auto-built setType string with a caller-supplied raw
    one, for exercising loadSettingsSchema()'s own descriptor-parsing (e.g. a
    real, non-synthetic setType string) rather than its derived dataType.
    """
    config_dir = root / "config"
    api_dir = root / "api"
    session_dir = root / "session"
    for folder in (config_dir, api_dir, session_dir):
        folder.mkdir()
    (config_dir / "app.conf").write_text(SEED_APP_CONF)

    # UI_WAIT_FOR_SETTINGS=True keeps getReloadWaitRequired() from reading the (absent) API files.
    settings = [["General", "UI_WAIT_FOR_SETTINGS", "boolean", True], *settings]

    if not schema_unavailable:
        schema = {key: data_type for _group, key, data_type, _value in settings}
        for key in (omit_from_schema or []):
            schema.pop(key, None)
        if schema_overrides:
            schema.update(schema_overrides)
        schema_rows = [{"setKey": key, "setType": _set_type_descriptor(data_type)} for key, data_type in schema.items()]
        for row in schema_rows:
            if raw_descriptor_overrides and row["setKey"] in raw_descriptor_overrides:
                row["setType"] = raw_descriptor_overrides[row["setKey"]]
        (api_dir / "table_settings.json").write_text(json.dumps({"data": schema_rows}))

    env = dict(os.environ, NETALERTX_CONFIG=str(config_dir), NETALERTX_API=str(api_dir))
    result = subprocess.run(
        [PHP_BIN, "-d", f"session.save_path={session_dir}", "-d", "display_errors=stderr", "-r", PHP_RUNNER],
        input=json.dumps({"front": str(FRONT_DIR), "settings": settings}),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=True,
    )
    return result, (config_dir / "app.conf").read_text()


@pytest.fixture(scope="module")
def app_conf(tmp_path_factory):
    """Run util.php saveSettings() once for all cases and return the generated app.conf source."""
    settings = []
    for case_id, typed in CASES.items():
        settings.append(["Test", scalar_key(case_id), "string", typed])
        settings.append(["Test", array_key(case_id), "array", ["plain", typed]])

    result, source = save_settings(tmp_path_factory.mktemp("app_conf"), settings)
    assert json.loads(result.stdout)["success"] is True, result.stdout + result.stderr
    return source


def test_save_settings_rejects_a_type_confusion_attempt(tmp_path):
    """A key registered as `string` but submitted tagged `dataType: "json"`
    must be rejected outright, not routed through the unescaped branch -
    the type used to pick a serialization branch must come from the
    setting's own registered schema, never the submitted tag."""
    original_source = SEED_APP_CONF
    payload = "__import__('os').system('id')"
    settings = [["General", "ATTACK_KEY", "json", payload]]
    result, source = save_settings(
        tmp_path,
        settings,
        schema_overrides={"ATTACK_KEY": "string"},
    )
    assert '"success":true' not in result.stdout, result.stdout + result.stderr
    assert payload not in source, "the malicious payload must never reach app.conf"
    assert source == original_source, "a rejected save must leave the existing app.conf completely untouched"


def test_save_settings_rejects_an_unregistered_key(tmp_path):
    """A submitted key with no entry at all in the registered schema must
    reject the whole save, not silently write an orphan key. Asserts on
    the specific "not a registered setting" message (not just that the
    save failed somehow) - a type mismatch would also coincidentally
    reject an unregistered key once dataType comparison runs against a
    missing schema entry, so checking only pass/fail wouldn't actually
    prove this specific check ran."""
    original_source = SEED_APP_CONF
    settings = [["General", "NOT_A_REAL_SETTING", "string", "whatever"]]
    result, source = save_settings(tmp_path, settings, omit_from_schema=["NOT_A_REAL_SETTING"])
    assert "NOT_A_REAL_SETTING is not a registered setting" in result.stdout, result.stdout + result.stderr
    assert "NOT_A_REAL_SETTING" not in source
    assert source == original_source


def test_save_settings_never_persists_metadata_entries(tmp_path):
    """A `KEY__metadata` entry (the auto-generated, never-read-back UI
    decoration every real save submits alongside its real settings) must
    not appear in the written app.conf at all - the save itself must still
    succeed, since this is the ordinary, legitimate shape of every save."""
    settings = [
        ["Test", "REAL_KEY", "string", "a value"],
        ["Test", "REAL_KEY__metadata", "json", '{"dataType": "string"}'],
    ]
    result, source = save_settings(tmp_path, settings)
    assert json.loads(result.stdout)["success"] is True, result.stdout + result.stderr
    assert "REAL_KEY='a value'" in source
    assert "REAL_KEY__metadata" not in source


def test_save_settings_fails_closed_when_schema_is_unavailable(tmp_path):
    """If table_settings.json itself can't be read, the save must be
    rejected outright - never fall back to trusting the submitted tags."""
    original_source = SEED_APP_CONF
    settings = [["General", "SOME_KEY", "string", "value"]]
    result, source = save_settings(tmp_path, settings, schema_unavailable=True)
    assert '"success":true' not in result.stdout, result.stdout + result.stderr
    assert source == original_source


def test_save_settings_parses_a_real_setType_with_embedded_html_quotes(tmp_path):
    """loadSettingsSchema()'s descriptor parsing must not corrupt a legitimate
    setting whose Python-dict-repr-style setType embeds literal double quotes
    inside one of its own single-quoted values (e.g. an HTML attribute in a
    button's placeholder) - a blind global single-to-double quote swap turns
    the embedded `class="..."` into three competing, prematurely-closing
    quotes, silently dropping the setting out of the registered schema and
    rejecting every real save that includes it. This is CUSTPROP_actions's
    own real, unmodified setType string from a live table_settings.json."""
    real_custprop_actions_set_type = (
        "{'dataType': 'none', 'elements': ["
        "{'elementType': 'span', 'elementOptions': ["
        "{'cssClasses': 'input-group-addon pointer actionIcon'}, "
        "{'placeholder': '<i class=\"far fa-trash-alt\"></i>'}, "
        "{'onClick': 'removeDataTableRow(this)'}], 'transformers': []}, "
        "{'elementType': 'span', 'elementOptions': ["
        "{'cssClasses': 'input-group-addon pointer actionIcon'}, "
        "{'placeholder': '<i class=\"far fa-clone\"></i>'}, "
        "{'onClick': 'cloneDataTableRow(this)'}], 'transformers': []}]}"
    )
    settings = [["General", "CUSTPROP_actions", "none", ""]]
    result, _source = save_settings(
        tmp_path,
        settings,
        raw_descriptor_overrides={"CUSTPROP_actions": real_custprop_actions_set_type},
    )
    assert json.loads(result.stdout)["success"] is True, result.stdout + result.stderr


def test_save_settings_rejects_a_bare_json_scalar(tmp_path):
    """A key legitimately registered as `json` (hypothetical - today only
    `__metadata` uses this type, and that's always skipped before reaching
    this check) must still have its value be a JSON object or array, not a
    bare scalar token. `null`/`true`/`false` are valid JSON but not valid
    standalone Python source - exec()'ing a line like `KEY=null` would raise
    NameError and abort parsing of the whole app.conf file, taking every
    other setting down with it."""
    original_source = SEED_APP_CONF
    settings = [["General", "FUTURE_JSON_KEY", "json", "null"]]
    result, source = save_settings(tmp_path, settings)
    assert '"success":true' not in result.stdout, result.stdout + result.stderr
    assert "FUTURE_JSON_KEY must be a JSON object or array" in result.stdout, result.stdout + result.stderr
    assert source == original_source


def setting_line(source, key):
    """Return the single app.conf line that assigns key."""
    lines = [line for line in source.splitlines() if line.startswith(f"{key}=")]
    assert len(lines) == 1, f"expected one {key}= line, got {lines}"
    return lines[0]


def parse_app_conf(source):
    """Compile source with all warnings as errors and exec it like the backend app.conf readers."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        code = compile(source, "app.conf", "exec")
    conf = {}
    exec(code, {"__builtins__": {}}, conf)
    return conf


def test_write_file_fully_rejects_a_short_write():
    """writeFileFully() (util.php) must not treat a short write as success.

    fwrite()'s return value is the byte count actually written, not a
    boolean - checking only `!== false` (the pre-fix check) accepts a
    short write silently, the same way checking only `fclose()`'s absence
    of a thrown error would miss a deferred flush-to-disk failure that
    only surfaces at close time. A custom stream wrapper simulates a
    write that always reports exactly half the requested bytes, so this
    is independent of real disk/filesystem conditions.
    """
    runner = """
class ShortWriteStream {
    public $context;
    public function stream_open($path, $mode, $options, &$opened_path) { return true; }
    public function stream_write($data) { return (int) floor(strlen($data) / 2); }
    public function stream_flush() { return true; }
    public function stream_close() { return true; }
    public function stream_stat() { return []; }
    public function url_stat($path, $flags) { return []; }
}
stream_wrapper_register('shortwrite', 'ShortWriteStream');
if (!function_exists('apache_request_headers')) { function apache_request_headers() { return []; } }
$_SERVER['DOCUMENT_ROOT'] = $argv[1];
$_SERVER['HTTP_HOST'] = 'localhost';
$_SERVER['REQUEST_URI'] = '/php/server/util.php';
session_start();
$_SESSION['csrf_token'] = 'x';
require $argv[1] . '/php/server/util.php';
var_dump(writeFileFully('shortwrite://fake', 'a string long enough that half of it is not all of it'));
"""
    with _temp_php_env() as (config_dir, api_dir, session_dir):
        env = dict(os.environ, NETALERTX_CONFIG=str(config_dir), NETALERTX_API=str(api_dir))
        result = subprocess.run(
            [PHP_BIN, "-d", f"session.save_path={session_dir}", "-r", runner, str(FRONT_DIR)],
            capture_output=True, text=True, env=env, timeout=30,
        )
    assert "bool(false)" in result.stdout, result.stdout + result.stderr


def test_write_file_fully_accepts_a_complete_write():
    """The ordinary case: a full write to a real file must still succeed,
    restricted to the requested mode, with the exact content intact -
    confirms the stricter byte-count/fclose checks don't also reject
    legitimate writes."""
    runner = """
if (!function_exists('apache_request_headers')) { function apache_request_headers() { return []; } }
$_SERVER['DOCUMENT_ROOT'] = $argv[1];
$_SERVER['HTTP_HOST'] = 'localhost';
$_SERVER['REQUEST_URI'] = '/php/server/util.php';
session_start();
$_SESSION['csrf_token'] = 'x';
require $argv[1] . '/php/server/util.php';
$path = $argv[2];
$ok = writeFileFully($path, 'a normal, complete write', 0600);
var_dump($ok);
var_dump(file_get_contents($path));
var_dump(fileperms($path) & 0777);
"""
    with _temp_php_env() as (config_dir, api_dir, session_dir):
        target = config_dir / "normal_write_test.txt"
        env = dict(os.environ, NETALERTX_CONFIG=str(config_dir), NETALERTX_API=str(api_dir))
        result = subprocess.run(
            [PHP_BIN, "-d", f"session.save_path={session_dir}", "-r", runner, str(FRONT_DIR), str(target)],
            capture_output=True, text=True, env=env, timeout=30,
        )
    assert "bool(true)" in result.stdout, result.stdout + result.stderr
    assert 'string(24) "a normal, complete write"' in result.stdout
    assert "int(384)" in result.stdout  # 0600 in decimal


@contextmanager
def _temp_php_env():
    """Create and tear down a minimal config/api/session directory set
    with a seeded app.conf, the same shape save_settings() builds -
    shared by the writeFileFully() tests above, which need the real
    require chain (globals.php -> security.php -> util.php) but not a
    full savesettings dispatch."""
    with tempfile.TemporaryDirectory() as root:
        root = Path(root)
        config_dir, api_dir, session_dir = root / "config", root / "api", root / "session"
        for folder in (config_dir, api_dir, session_dir):
            folder.mkdir()
        (config_dir / "app.conf").write_text(SEED_APP_CONF)
        yield config_dir, api_dir, session_dir


def _can_bind_mount():
    """True if this environment can create and tear down a bind mount
    without a password prompt - not available in every CI/sandbox."""
    probe = Path("/tmp") / f"bindmount_probe_{os.getpid()}"
    src, dst = probe.with_suffix(".src"), probe.with_suffix(".dst")
    try:
        src.write_text("x")
        dst.write_text("x")
        mounted = subprocess.run(
            ["sudo", "-n", "mount", "--bind", str(src), str(dst)],
            capture_output=True, timeout=10,
        ).returncode == 0
        if mounted:
            subprocess.run(["sudo", "-n", "umount", str(dst)], capture_output=True, timeout=10)
        return mounted
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        src.unlink(missing_ok=True)
        try:
            dst.unlink(missing_ok=True)
        except OSError:
            # A timed-out umount can leave dst still mounted - unlinking a
            # bind-mounted file's own directory entry fails EBUSY, same
            # reason rename() fails in the test this probe gates.
            pass


def test_can_bind_mount_survives_a_subprocess_timeout(monkeypatch):
    """A hung mount/umount call raises subprocess.TimeoutExpired, which is
    not an OSError - _can_bind_mount() runs inside a skipif decorator
    argument, so letting that escape would fail this whole module's
    collection instead of just skipping the gated test."""
    def _timeout(*args, **kwargs):
        """Simulate subprocess.run() hanging past its timeout on every call."""
        raise subprocess.TimeoutExpired(cmd="mount", timeout=10)

    monkeypatch.setattr(subprocess, "run", _timeout)
    assert _can_bind_mount() is False


def test_can_bind_mount_tolerates_a_busy_destination_during_cleanup(monkeypatch):
    """If umount itself timed out, dst can still be an active mount point -
    unlinking it then raises OSError (EBUSY), which must not escape the
    cleanup path and mask the real (timeout) failure."""
    def _mount_succeeds_umount_hangs(cmd, **kwargs):
        """Simulate the mount call succeeding but the matching umount call hanging past its timeout."""
        if cmd[1:3] == ["-n", "umount"]:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=10)
        return subprocess.CompletedProcess(cmd, returncode=0)

    monkeypatch.setattr(subprocess, "run", _mount_succeeds_umount_hangs)

    real_unlink = Path.unlink

    def _busy_unlink(self, missing_ok=False):
        """Simulate unlink() raising EBUSY for the still-mounted dst path, passing through for everything else."""
        if self.suffix == ".dst":
            raise OSError(16, "Device or resource busy")
        return real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", _busy_unlink)

    assert _can_bind_mount() is False


@pytest.mark.skipif(not _can_bind_mount(), reason="passwordless bind-mount not available in this environment")
def test_save_succeeds_when_app_conf_is_a_single_file_bind_mount(tmp_path):
    """saveSettings() must keep working on docs/MIGRATION.md's documented
    single-file mount (`/local_data_dir/config/app.conf:/data/config/app.conf`),
    not just the recommended directory mount.

    rename() onto a path that is itself a bind-mounted file fails with
    EBUSY on Linux - confirmed live by mounting a real file this way and
    attempting the exact rename() the atomic-write path uses, before
    writing this test - because it requires relinking the destination's
    own directory entry, which the kernel refuses for an active mount
    point. The config *directory* isn't a mount point in this deployment
    shape (only the one file inside it is), so creating the temp file
    succeeds; only the final rename() onto the mounted file fails. Must
    fall back to writing that file's content directly in that case, the
    same way every version before the atomic-write change did - the
    config directory's own file can still be written through, just not
    relinked.
    """
    config_dir = tmp_path / "config"
    api_dir = tmp_path / "api"
    session_dir = tmp_path / "session"
    for folder in (config_dir, api_dir, session_dir):
        folder.mkdir()

    host_file = tmp_path / "host_app.conf"
    host_file.write_text(SEED_APP_CONF)
    mounted_file = config_dir / "app.conf"
    mounted_file.write_text(SEED_APP_CONF)
    subprocess.run(["sudo", "-n", "mount", "--bind", str(host_file), str(mounted_file)], check=True, timeout=10)
    try:
        settings = [
            ["General", "UI_WAIT_FOR_SETTINGS", "boolean", True],
            ["Test", "S_MOUNT_CHECK", "string", "mounted-ok"],
        ]
        schema_rows = [{"setKey": key, "setType": _set_type_descriptor(data_type)} for _group, key, data_type, _value in settings]
        (api_dir / "table_settings.json").write_text(json.dumps({"data": schema_rows}))
        env = dict(os.environ, NETALERTX_CONFIG=str(config_dir), NETALERTX_API=str(api_dir))
        result = subprocess.run(
            [PHP_BIN, "-d", f"session.save_path={session_dir}", "-d", "display_errors=stderr", "-r", PHP_RUNNER],
            input=json.dumps({"front": str(FRONT_DIR), "settings": settings}),
            capture_output=True, text=True, env=env, timeout=60,
        )
        assert result.returncode == 0 and '"success":true' in result.stdout, result.stdout + result.stderr

        # The write must have landed through the mount, visible from the
        # host-side path too, not just diverged onto a new inode the mount
        # no longer points at.
        assert "S_MOUNT_CHECK='mounted-ok'" in mounted_file.read_text()
        assert "S_MOUNT_CHECK='mounted-ok'" in host_file.read_text()

        leftover_temp_files = [p.name for p in config_dir.iterdir() if ".tmp-" in p.name]
        assert leftover_temp_files == [], f"temp file(s) left behind: {leftover_temp_files}"
    finally:
        subprocess.run(["sudo", "-n", "umount", str(mounted_file)], timeout=10)


def test_save_leaves_no_leftover_temp_file_and_sets_restrictive_permissions(tmp_path):
    """saveSettings() must write through a temp file and rename() it over the
    real path, not truncate app.conf in place - a concurrent
    read_config_file() call (server/helper.py) catching the file mid-rewrite
    would otherwise see a successful-but-empty parse (0 bytes is valid,
    empty Python source), indistinguishable from a key that was simply
    never set. No '.tmp-*' file should survive a successful save, and the
    final file must keep the 0600 mode the entrypoint deploys app.conf
    with - a fresh temp file created by fopen() would otherwise pick up the
    process umask instead."""
    result, _source = save_settings(tmp_path, [["Test", "PLUGINS_KEEP_HIST", "integer", "5"]])
    assert json.loads(result.stdout)["success"] is True, result.stdout + result.stderr

    config_dir = tmp_path / "config"
    leftover_temp_files = [p.name for p in config_dir.iterdir() if ".tmp-" in p.name]
    assert leftover_temp_files == [], f"temp file(s) left behind: {leftover_temp_files}"

    mode = stat.S_IMODE((config_dir / "app.conf").stat().st_mode)
    assert mode == 0o600, f"expected app.conf to be 0600, got {oct(mode)}"


def test_warning_check_rejects_unescaped_backslash():
    """The warnings-as-errors compile rejects the unescaped regex source that util.php emitted before escaping."""
    with pytest.raises(SyntaxError):
        parse_app_conf(r"X='192\.0\.2\..*'")


def test_generated_app_conf_compiles(app_conf):
    """The whole app.conf written by saveSettings() compiles without warnings."""
    parse_app_conf(app_conf)


@pytest.mark.parametrize("case_id", CASES.keys())
def test_scalar_string_round_trip(app_conf, case_id):
    """A scalar string setting written by saveSettings() compiles cleanly and parses back to the typed value."""
    key = scalar_key(case_id)
    conf = parse_app_conf(setting_line(app_conf, key))
    assert conf[key] == CASES[case_id].replace("'", "{s-quote}")


@pytest.mark.parametrize("case_id", CASES.keys())
def test_array_string_round_trip(app_conf, case_id):
    """An array string setting written by saveSettings() compiles cleanly and parses back to the typed values."""
    key = array_key(case_id)
    conf = parse_app_conf(setting_line(app_conf, key))
    assert conf[key] == ["plain", CASES[case_id].replace("'", "{s-quote}")]


def test_doc_regex_exact_source(app_conf):
    """The documentation regex is emitted with doubled backslashes and parses back unchanged."""
    scalar = setting_line(app_conf, scalar_key("doc_regex"))
    array = setting_line(app_conf, array_key("doc_regex"))
    assert scalar == r"S_DOC_REGEX='192\\.0\\.2\\..*'"
    assert array == r"A_DOC_REGEX=['plain','192\\.0\\.2\\..*']"
    assert parse_app_conf(scalar)["S_DOC_REGEX"] == r"192\.0\.2\..*"
    assert parse_app_conf(array)["A_DOC_REGEX"] == ["plain", r"192\.0\.2\..*"]


@pytest.mark.parametrize("typed", ["", " ", "abc", "1.2.3", "1e", "0x1F"])
def test_invalid_integer_is_not_saved(tmp_path, typed):
    """A number field that is empty or not a number is refused by name and app.conf stays as it was."""
    result, source = save_settings(tmp_path, [["Test", "PLUGINS_KEEP_HIST", "integer", typed]])
    assert "PLUGINS_KEEP_HIST must be a number" in result.stdout
    assert source == SEED_APP_CONF


@pytest.mark.parametrize(("typed", "expected"), [
    ("250", 250), (250, 250), (" 250 ", 250), ("0", 0), ("-1", -1), ("007", 7), ("-007", -7), ("0.5", 0.5), ("00.5", 0.5), (".5", 0.5), ("-.5", -0.5), ("1.", 1.0), ("1e3", 1000.0),
    ("1.2345678901234567", 1.2345678901234567), ("100000000000000000001", 100000000000000000001),
])
def test_integer_round_trip(tmp_path, typed, expected):
    """A number written by saveSettings() compiles and parses back to its value."""
    result, source = save_settings(tmp_path, [["Test", "PLUGINS_KEEP_HIST", "integer", typed]])
    assert json.loads(result.stdout)["success"] is True, result.stdout + result.stderr
    assert parse_app_conf(source)["PLUGINS_KEEP_HIST"] == expected
