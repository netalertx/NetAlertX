"""Check the PHP runtime installed in the Docker test environment."""

import os
import re
import shutil
import subprocess

import pytest


pytestmark = pytest.mark.skipif(
    os.environ.get("ENVIRONMENT") != "alpine",
    reason="PHP package checks require the Alpine Docker environment",
)


@pytest.mark.parametrize("binary", ["php83", "php-fpm83", "php-cgi83"])
def test_php_security_version(binary):
    """Require PHP 8.3.37 or newer in every installed PHP 8.3 SAPI."""
    executable = shutil.which(binary)
    assert executable is not None, f"Missing required PHP binary: {binary}"

    result = subprocess.run(
        [executable, "-v"], capture_output=True, text=True, check=True, timeout=60
    )
    match = re.search(r"PHP (\d+)\.(\d+)\.(\d+)", result.stdout)
    assert match is not None, result.stdout
    version = tuple(int(part) for part in match.groups())
    assert version[:2] == (8, 3), f"Unexpected PHP branch for {binary}: {result.stdout}"
    assert version >= (8, 3, 37), (
        f"{binary} requires PHP 8.3.37 or newer: {result.stdout}"
    )
