#!/usr/bin/env python3
"""
Pytest configuration and fixtures for UI tests
"""

import pytest

import sys
import os

# Add test directory to path
sys.path.insert(0, os.path.dirname(__file__))

from test_helpers import (  # noqa: E402 [flake8 lint suppression]
    get_driver,
    get_api_token,
    get_driver_service_pid,
    capture_process_tree,
    kill_process_tree,
    BASE_URL,
    API_BASE_URL,
)


@pytest.fixture(scope="function")
def driver():
    """Provide a Selenium WebDriver instance for each test.

    get_driver() spawns a brand-new chromedriver service (and the chrome
    process it manages) for every single test - across a suite with
    hundreds of these, even an occasional process that survives
    driver.quit() (a stuck renderer, a crashpad handler still running)
    compounds into progressive resource exhaustion by the end of a long
    run. The process tree is captured *before* driver.quit() runs, not
    after: quit() stops the chromedriver service, and any child that
    survives it is reparented the moment it does, becoming unreachable
    through this same PID afterward - capturing first is what makes the
    following kill_process_tree() call a real belt-and-suspenders safety
    net on top of quit()'s own shutdown sequence, not a no-op most of the
    time.
    """
    driver_instance = get_driver()
    if not driver_instance:
        pytest.skip("Browser not available")

    yield driver_instance

    service_pid = get_driver_service_pid(driver_instance)
    captured_procs = capture_process_tree(service_pid) if service_pid is not None else []
    try:
        driver_instance.quit()
    except Exception:
        pass
    kill_process_tree(captured_procs)


@pytest.fixture(scope="session")
def api_token():
    """Provide API token for the session"""
    token = get_api_token()
    if not token:
        pytest.skip("API token not available")
    return token


@pytest.fixture(scope="session")
def base_url():
    """Provide base URL for UI"""
    return BASE_URL


@pytest.fixture(scope="session")
def api_base_url():
    """Provide base URL for API"""
    return API_BASE_URL
