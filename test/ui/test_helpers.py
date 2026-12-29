#!/usr/bin/env python3
"""
Shared test utilities and configuration
"""

import os
import psutil
import requests
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import WebDriverException

# Configuration
BASE_URL = os.getenv("UI_BASE_URL", "http://localhost:20211")
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:20212")


def get_api_token():
    """Get API token from config file or environment"""
    # Check environment first
    if os.getenv("API_TOKEN"):
        return os.getenv("API_TOKEN")

    config_path = "/data/config/app.conf"
    try:
        with open(config_path, 'r') as f:
            for line in f:
                if line.startswith('API_TOKEN='):
                    token = line.split('=', 1)[1].strip()
                    # Remove both single and double quotes
                    token = token.strip('"').strip("'")
                    return token
    except FileNotFoundError:
        print(f"⚠ Config file not found: {config_path}")
    return None


# Load API_TOKEN at module initialization
API_TOKEN = get_api_token()


def get_driver(download_dir=None):
    """Create a Selenium WebDriver for Chrome/Chromium

    Args:
        download_dir: Optional directory for downloads. If None, uses /tmp/selenium_downloads
    """

    # Check if chromedriver exists
    chromedriver_paths = ['/usr/bin/chromedriver', '/usr/local/bin/chromedriver']
    chromium_paths = ['/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome']

    chromedriver = None
    for path in chromedriver_paths:
        if os.path.exists(path):
            chromedriver = path
            break

    chromium = None
    for path in chromium_paths:
        if os.path.exists(path):
            chromium = path
            break

    if not chromedriver:
        print(f"⚠ chromedriver not found in {chromedriver_paths}")
        return None

    if not chromium:
        print(f"⚠ chromium not found in {chromium_paths}")
        return None

    # Setup download directory
    if download_dir is None:
        download_dir = "/tmp/selenium_downloads"
    os.makedirs(download_dir, exist_ok=True)

    chrome_options = Options()
    chrome_options.add_argument('--headless=new')
    chrome_options.add_argument('--no-sandbox')
    chrome_options.add_argument('--disable-dev-shm-usage')
    chrome_options.add_argument('--disable-gpu')
    chrome_options.add_argument('--disable-software-rasterizer')
    chrome_options.add_argument('--disable-extensions')
    chrome_options.add_argument('--window-size=1920,1080')
    chrome_options.binary_location = chromium

    # Configure downloads
    prefs = {
        "download.default_directory": download_dir,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": False
    }
    chrome_options.add_experimental_option("prefs", prefs)

    try:
        service = Service(chromedriver)
        driver = webdriver.Chrome(service=service, options=chrome_options)
        driver.download_dir = download_dir  # Store for later use
        return driver
    except Exception as e:
        print(f"⚠ Could not start Chromium: {e}")
        import traceback
        traceback.print_exc()
        return None


def get_driver_service_pid(driver):
    """Return the PID of *driver*'s underlying chromedriver service process,
    or None if it can't be determined - used by the driver fixture's
    teardown to verify (and if necessary force-clean) the whole process
    tree after driver.quit(), since that PID is no longer reachable once
    the driver object itself has been quit."""
    service = getattr(driver, "service", None)
    process = getattr(service, "process", None)
    return process.pid if process is not None else None


def capture_process_tree(pid):
    """Return psutil.Process handles for *pid* and its current descendants,
    captured now while they're confirmed running.

    Must be captured BEFORE driver.quit() runs, not after: quit() stops
    the chromedriver service process, and any child that survives it gets
    reparented the moment its parent exits - a lookup by this same *pid*
    afterward finds nothing (psutil.Process(pid) raises NoSuchProcess
    immediately, or .children() simply can't see processes no longer
    parented under it), so the surviving descendants this whole mechanism
    exists to clean up become unreachable through this PID. Capturing
    psutil.Process handles here (rather than just the bare pid) also means
    a later kill_process_tree() call is safe even if this PID gets reused
    by an unrelated process in between - psutil binds each handle to the
    process's creation time at construction and refuses to signal a
    different process that happens to share the same PID later.

    Tolerates the process or a descendant having already exited during
    enumeration (a normal race, not an error, and confirmed reproducible:
    psutil's own children() can raise NoSuchProcess if the parent exits
    between this function's own existence check and the enumeration
    call) - returns whatever was captured, possibly []."""
    try:
        proc = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return []
    try:
        descendants = proc.children(recursive=True)
    except psutil.NoSuchProcess:
        descendants = []
    return descendants + [proc]


def kill_process_tree(procs, timeout=3):
    """Kill every process in *procs* (as captured by capture_process_tree(),
    ideally before whatever normal shutdown - e.g. driver.quit() - already
    ran) and wait for them to exit.

    get_driver() spawns a brand-new chromedriver service (and the chrome
    process it manages, which in turn spawns renderer/GPU/crashpad
    children) for every single test - driver.quit() asks that whole tree to
    exit, but chromedriver/chrome's own shutdown sequence doesn't guarantee
    every descendant actually does (a stuck renderer, a crashpad handler
    still writing a report). Across a suite with hundreds of fresh
    chromedriver+chrome launches, even an occasional leaked process
    compounds into progressive resource exhaustion by the end of a long
    run - confirmed to intermittently break real CI runs, not just a
    repeatedly-rerun local devcontainer. Never raises on a process that
    exits between being captured and being killed (a normal race, not an
    error)."""
    for p in procs:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
    if procs:
        psutil.wait_procs(procs, timeout=timeout)


def force_kill_process_tree(pid, timeout=3):
    """Kill *pid* and every still-alive descendant of it, looked up right now.

    A convenience wrapper combining capture_process_tree()+kill_process_tree()
    for direct, PID-based cleanup after the fact. See capture_process_tree()'s
    own docstring for why a driver-fixture teardown specifically should call
    capture_process_tree() *before* driver.quit() instead of calling this
    function afterward - this one can only find whatever is still part of
    *pid*'s tree at the moment it's called, which for a chromedriver PID
    that already quit is nothing."""
    kill_process_tree(capture_process_tree(pid), timeout=timeout)


def api_get(endpoint, api_token, timeout=5):
    """Make GET request to API - endpoint should be path only (e.g., '/devices')"""
    headers = {"Authorization": f"Bearer {api_token}"}
    # Handle both full URLs and path-only endpoints
    url = endpoint if endpoint.startswith('http') else f"{API_BASE_URL}{endpoint}"
    return requests.get(url, headers=headers, timeout=timeout)


def api_post(endpoint, api_token, data=None, timeout=5):
    """Make POST request to API - endpoint should be path only (e.g., '/devices')"""
    headers = {"Authorization": f"Bearer {api_token}"}
    # Handle both full URLs and path-only endpoints
    url = endpoint if endpoint.startswith('http') else f"{API_BASE_URL}{endpoint}"
    return requests.post(url, headers=headers, json=data, timeout=timeout)


# --- Page load and element wait helpers (used by UI tests) ---
def wait_for_page_load(driver, timeout=10):
    """Wait until the browser reports the document readyState is 'complete'.
    Treats the transient WebDriverException Chrome raises when execute_script
    races the tail end of an in-flight navigation ("aborted by navigation: Not
    attached to an active page") as "not ready yet" rather than a hard
    failure - a single poll landing in that window shouldn't fail the whole
    wait, since the next poll (bounded by the same timeout) succeeds once the
    navigation actually settles."""
    def _ready(d):
        try:
            return d.execute_script("return document.readyState") == "complete"
        except WebDriverException:
            return False
    WebDriverWait(driver, timeout).until(_ready)


def wait_for_element_by_css(driver, css_selector, timeout=10):
    """Wait for presence of an element matching a CSS selector and return it."""
    return WebDriverWait(driver, timeout).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, css_selector))
    )


def wait_for_input_value(driver, element_id, timeout=10):
    """Wait for the input with given id to have a non-empty value and return it."""
    def _get_val(d):
        try:
            el = d.find_element(By.ID, element_id)
            val = el.get_attribute("value")
            return val if val else False
        except Exception:
            return False

    return WebDriverWait(driver, timeout).until(_get_val)
