"""Regression test for query_replace_config.php's closure as a validation
bypass: app.conf, workflows.json, and devices.csv all moved to their own
validated, Python-native restore paths, so this legacy endpoint's allowlist
is now empty - every filename it used to accept must be rejected outright,
with a payload that *would* have succeeded under the old allowlist, proving
the endpoint can no longer write any of them at all.
"""

import base64
import os
import shutil
import subprocess
from pathlib import Path

import pytest

FRONT_DIR = Path(__file__).resolve().parents[2] / "front"
PHP_BIN = shutil.which("php") or shutil.which("php83")

pytestmark = pytest.mark.skipif(PHP_BIN is None, reason="PHP CLI (php or php83) not available")

PHP_RUNNER = (
    '$in = json_decode(stream_get_contents(STDIN), true);'
    'if (!function_exists("apache_request_headers")) { function apache_request_headers() { return []; } }'
    '$_SERVER["DOCUMENT_ROOT"] = $in["front"];'
    '$_SERVER["HTTP_HOST"] = "localhost";'
    '$_SERVER["REQUEST_METHOD"] = "POST";'
    '$_SERVER["REQUEST_URI"] = "/php/server/query_replace_config.php";'
    'session_start();'
    '$_SESSION["csrf_token"] = "test-harness-csrf-token";'
    '$_POST = ['
    '  "csrf_token" => "test-harness-csrf-token",'
    '  "fileName" => $in["fileName"],'
    '  "base64data" => $in["base64data"],'
    '];'
    'require $in["front"] . "/php/server/query_replace_config.php";'
)

SEED_APP_CONF = "TIMEZONE='UTC'\nSETPWD_enable_password=False\n"


def _run(root, file_name, content):
    """Dispatch query_replace_config.php's real POST handler via PHP CLI
    against a scratch config dir, returning its output and that dir."""
    config_dir = root / "config"
    session_dir = root / "session"
    config_dir.mkdir()
    session_dir.mkdir()
    (config_dir / "app.conf").write_text(SEED_APP_CONF)

    env = dict(os.environ, NETALERTX_CONFIG=str(config_dir))
    result = subprocess.run(
        [PHP_BIN, "-d", f"session.save_path={session_dir}", "-d", "display_errors=stderr", "-r", PHP_RUNNER],
        input='{"front": "%s", "fileName": "%s", "base64data": "%s"}' % (
            str(FRONT_DIR), file_name, base64.b64encode(content).decode()
        ),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=True,
    )
    return result, config_dir


@pytest.mark.parametrize(("file_name", "content"), [
    ("app.conf", b"ANY_KEY='x'\n"),
    ("workflows.json", b"[]"),
    ("devices.csv", b"devMac,devName\naa:bb:cc:dd:ee:ff,Test\n"),
])
def test_legacy_endpoint_rejects_every_previously_allowed_filename(tmp_path, file_name, content):
    """Every filename query_replace_config.php's allowlist used to accept
    is now rejected outright, with nothing written to the config dir."""
    result, config_dir = _run(tmp_path, file_name, content)
    assert "Invalid fileName." in result.stdout, result.stdout + result.stderr
    assert "Configuration file saved successfully" not in result.stdout
    # Nothing under the config dir besides the seed app.conf this test itself wrote.
    assert [p.name for p in config_dir.iterdir()] == ["app.conf"]
    assert (config_dir / "app.conf").read_text() == SEED_APP_CONF
