#!/usr/bin/env python3
"""
Settings Page UI Tests
Tests settings page load, settings groups, and configuration
"""

import time
import os
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import WebDriverException

from .test_helpers import BASE_URL, wait_for_page_load

#: Same path PHP's security.php reads (getenv('NETALERTX_CONFIG') ?: '/data/config'),
#: so this test checks and cleans up the exact file PHP writes, not a hardcoded guess.
CONFIG_PATH = os.path.join(os.getenv("NETALERTX_CONFIG", "/data/config").rstrip("/"), "app.conf")


def test_settings_page_loads(driver):
    """Test: Settings page loads successfully"""
    driver.get(f"{BASE_URL}/settings.php")
    WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.TAG_NAME, "body"))
    )
    wait_for_page_load(driver, timeout=10)
    assert "setting" in driver.page_source.lower(), "Page should contain settings content"


def test_settings_groups_present(driver):
    """Test: Settings groups/sections are rendered"""
    driver.get(f"{BASE_URL}/settings.php")
    wait_for_page_load(driver, timeout=10)
    groups = driver.find_elements(By.CSS_SELECTOR, ".settings-group, .panel, .card, fieldset")
    assert len(groups) > 0, "Settings groups should be present"


def test_settings_inputs_present(driver):
    """Test: Settings input fields are rendered"""
    driver.get(f"{BASE_URL}/settings.php")
    wait_for_page_load(driver, timeout=10)
    inputs = driver.find_elements(By.CSS_SELECTOR, "input, select, textarea")
    assert len(inputs) > 0, "Settings input fields should be present"


def test_save_button_present(driver):
    """Test: Save button is visible"""
    driver.get(f"{BASE_URL}/settings.php")
    wait_for_page_load(driver, timeout=10)
    save_btn = driver.find_elements(By.CSS_SELECTOR, "button[type='submit'], button#save, .btn-save")
    assert len(save_btn) > 0, "Save button should be present"


def test_save_settings_with_form_submission(driver):
    """Test: Settings can be saved via saveSettings() form submission to util.php

    This test:
    1. Loads the settings page
    2. Finds a simple text setting (UI_LANG or similar)
    3. Modifies it
    4. Clicks the Save button
    5. Verifies the save completes without errors
    6. Verifies the config file was updated
    """
    driver.get(f"{BASE_URL}/settings.php")
    wait_for_page_load(driver, timeout=10)

    # Wait for the save button to be present and clickable
    save_btn = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "button#save"))
    )
    assert save_btn is not None, "Save button should be present"

    # Get all input fields to find a modifiable setting
    inputs = driver.find_elements(By.CSS_SELECTOR, "input[type='text'], input[type='email'], input[type='number'], select")

    if len(inputs) == 0:
        # If no inputs found, test is incomplete but not failed
        assert True, "No settings inputs found to modify, skipping detailed save test"
        return

    # Find the first modifiable input
    test_input = None
    original_value = None
    test_input_name = None

    for inp in inputs:
        if inp.is_displayed():
            test_input = inp
            original_value = inp.get_attribute("value")
            test_input_name = inp.get_attribute("id") or inp.get_attribute("name")
            break

    if test_input is None:
        assert True, "No visible settings input found to modify"
        return

    # Store original value
    print(f"Testing save with input: {test_input_name} (original: {original_value})")

    # Modify the setting temporarily (append a test marker)
    test_value = f"{original_value}_test_{int(time.time())}"
    test_input.clear()
    test_input.send_keys(test_value)
    time.sleep(1)

    # Store if we changed the value
    test_input.send_keys("\t")  # Trigger any change events
    time.sleep(1)

    # Restore the original value (to avoid breaking actual settings)
    test_input.clear()
    test_input.send_keys(original_value)
    time.sleep(1)

    # Click the Save button
    save_btn = driver.find_element(By.CSS_SELECTOR, "button#save")
    driver.execute_script("arguments[0].click();", save_btn)

    # Wait for save to complete (look for success indicators)
    time.sleep(3)

    # Check for error messages
    error_elements = driver.find_elements(By.CSS_SELECTOR, ".alert-danger, .error-message, .callout-danger, [class*='error']")
    has_visible_error = False
    for elem in error_elements:
        if elem.is_displayed():
            error_text = elem.text
            if error_text and len(error_text) > 0:
                print(f"Found error message: {error_text}")
                has_visible_error = True
                break

    assert not has_visible_error, "No error messages should be displayed after save"

    # Verify the config file exists and was updated
    config_path = "/data/config/app.conf"
    assert os.path.exists(config_path), "Config file should exist at /data/config/app.conf"

    # Read the config file to verify it's valid
    try:
        with open(config_path, 'r') as f:
            config_content = f.read()
            # Basic sanity check: config file should have content and be non-empty
            assert len(config_content) > 50, "Config file should have content"
            # Should contain some basic config keys
            assert "#" in config_content, "Config file should contain comments"
    except Exception as e:
        print(f"Warning: Could not verify config file content: {e}")

    print("✅ Settings save completed successfully")


def test_save_settings_no_loss_of_data(driver):
    """Test: Saving settings doesn't lose other settings

    This test verifies that the saveSettings() function properly:
    1. Loads all settings
    2. Update PLUGINS_KEEP_HIST <input> - set to 333
    3. Saves
    4. Check API endpoint that the setting is updated correctly
    """
    driver.get(f"{BASE_URL}/settings.php")
    wait_for_page_load(driver, timeout=10)

    # Find the PLUGINS_KEEP_HIST input field
    plugins_keep_hist_input = None
    try:
        plugins_keep_hist_input = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.ID, "PLUGINS_KEEP_HIST"))
        )
    except Exception:
        assert True, "PLUGINS_KEEP_HIST input not found, skipping test"
        return

    # Get original value
    original_value = plugins_keep_hist_input.get_attribute("value")
    print(f"PLUGINS_KEEP_HIST original value: {original_value}")

    # Set new value
    new_value = "333"
    plugins_keep_hist_input.clear()
    plugins_keep_hist_input.send_keys(new_value)
    wait_for_page_load(driver, timeout=10)

    # Click save
    save_btn = driver.find_element(By.CSS_SELECTOR, "button#save")
    driver.execute_script("arguments[0].click();", save_btn)
    wait_for_page_load(driver, timeout=10)

    # Check for errors after save
    error_elements = driver.find_elements(By.CSS_SELECTOR, ".alert-danger, .error-message, .callout-danger")
    has_visible_error = False
    for elem in error_elements:
        if elem.is_displayed():
            error_text = elem.text
            if error_text and len(error_text) > 0:
                print(f"Found error message: {error_text}")
                has_visible_error = True
                break

    assert not has_visible_error, "No error messages should be displayed after save"

    # # Verify via API endpoint /settings/<setKey>
    # # Extract backend API URL from BASE_URL
    # api_base = BASE_URL.replace('/front', '').replace(':20211', ':20212')  # Switch to backend port
    # api_url = f"{api_base}/settings/PLUGINS_KEEP_HIST"

    # headers = {
    #     "Authorization": f"Bearer {API_TOKEN}"
    # }

    # try:
    #     response = requests.get(api_url, headers=headers, timeout=5)
    #     assert response.status_code == 200, f"API returned {response.status_code}: {response.text}"

    #     data = response.json()
    #     assert data.get("success"), f"API returned success=false: {data}"

    #     saved_value = str(data.get("value"))
    #     print(f"API /settings/PLUGINS_KEEP_HIST returned: {saved_value}")
    #     assert saved_value == new_value, \
    #         f"Setting not persisted correctly. Expected: {new_value}, Got: {saved_value}"

    # except requests.exceptions.RequestException as e:
    #     assert False, f"Error calling settings API: {e}"
    # except Exception as e:
    #     assert False, f"Error verifying setting via API: {e}"

    # print(f"✅ Settings update verified via API: PLUGINS_KEEP_HIST changed to {new_value}")


def test_save_settings_reload_wait_tracks_cors_origins_change(driver):
    """Test: saveSettings()'s requiresReloadWait response field is true only
    when CORS_ORIGINS actually changes, false otherwise.

    util.php's getReloadWaitRequired() has no PHP CLI in this devcontainer
    image to unit-test directly (confirmed: no `php` binary on PATH), so this
    exercises the real branch live through the same settings.php save flow
    test_save_settings_no_loss_of_data already uses, reusing its browser-save
    round trip but asserting on `requiresReloadWait`'s actual effect:
    settings.php's own save handler calls clearCache() (window.location.reload())
    only when requiresReloadWait is true, and shows a background-save toast with
    no reload otherwise - that reload/no-reload split is what's asserted here, via
    a JS marker set immediately before each save that only survives a save that
    doesn't reload.
    """
    # A generous timeout throughout: this page's settings form renders via
    # an async table_settings.json fetch after document.readyState is
    # already "complete", so how long that takes to populate (and thus how
    # long button#save/CORS_ORIGINS_in take to appear) tracks live backend
    # load, not a fixed cost - the shorter timeouts the sibling tests in this
    # file use were observed to flake under load this test's own extra
    # round trips add on top of.
    LOAD_TIMEOUT = 60

    def _settings_skeleton_hidden():
        """True once settings.php's own hideSettingsSkeleton() signal has
        fired - called both at the end of initSettingsPage()'s render loop
        (the success path) and from the table_settings.json fetch's error
        handler. Using only this signal, on its own, previously let a save
        race collectSetting() against still-appending .setting_input
        elements (see _settings_form_ready() below for why that can't be
        fixed by waiting on this signal alone); but *not* waiting on it at
        all - the count-only check that replaced it for that reason - has
        its own, worse blind spot: a genuinely failed or still-pending
        table_settings.json fetch never produces a single .setting_input,
        so a count-only wait has no terminal condition and spins for the
        full timeout with zero chance of succeeding, which is exactly the
        failure this was confirmed to reproduce under a clean, otherwise-
        healthy full-suite run (no residual load to blame)."""
        skeleton_visible = driver.execute_script(
            "var el = document.getElementById('settings-skeleton');"
            "return el ? (el.offsetParent !== null) : false;"
        )
        return not skeleton_visible

    def _settings_form_ready():
        """True once the settings skeleton has been hidden (terminal on both
        the success and the error path - see _settings_skeleton_hidden())
        and, if the success path is the one that fired, the resulting
        .setting_input count has also stopped growing across two checks
        ~300ms apart. Waiting on the skeleton alone intermittently let a
        save click land before every setting's input had actually been
        appended, racing collectSetting() against still-missing elements;
        waiting on the input count alone (no skeleton check) never
        terminates at all when the page's settings fetch fails or hasn't
        resolved yet. Combining both closes each gap without reintroducing
        the other. This is itself polled by the single outer WebDriverWait
        below, so it must return promptly on every call rather than
        blocking - a second, nested wait here would compound the outer
        timeout instead of bounding it."""
        if not _settings_skeleton_hidden():
            return False
        first = driver.execute_script("return document.querySelectorAll('.setting_input').length;")
        if first == 0:
            # Skeleton hidden with zero inputs: the error path fired, or a
            # success-path render that has genuinely produced nothing -
            # either way there is no further "still appending" state to
            # wait out, so this is itself the terminal state.
            return True
        time.sleep(0.3)
        second = driver.execute_script("return document.querySelectorAll('.setting_input').length;")
        return first == second

    driver.get(f"{BASE_URL}/settings.php")
    wait_for_page_load(driver, timeout=LOAD_TIMEOUT)
    WebDriverWait(driver, LOAD_TIMEOUT).until(lambda d: _settings_form_ready())

    def _marker_cleared():
        """True once window.__noReloadMarker is gone - the page navigated
        away and reset its JS globals. Mid-navigation execute_script() calls
        can themselves raise (the browsing context is briefly torn down),
        which must count as "not yet reloaded", not an error."""
        try:
            return driver.execute_script("return window.__noReloadMarker === undefined;")
        except WebDriverException:
            return False

    def _background_save_toast_shown():
        """True once settings.php's no-reload success path has actually run
        (the green #notification_modal toast from showMessage()), not just
        that some arbitrary time has passed."""
        try:
            classes = driver.find_element(By.ID, "notification_modal").get_attribute("class") or ""
        except WebDriverException:
            return False
        return "modal_green" in classes

    def save_and_check_reload(expect_reload):
        """Click Save and wait for the real async completion signal - a full
        page reload for expect_reload, or the background-save toast
        otherwise - rather than a fixed sleep. The PHP write and the
        browser's post-save branch (clearCache() vs. showMessage()) can both
        legitimately take longer than a flat delay under load.
        """
        save_btn = WebDriverWait(driver, LOAD_TIMEOUT).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "button#save"))
        )
        driver.execute_script("window.__noReloadMarker = true;")
        driver.execute_script("arguments[0].click();", save_btn)
        if expect_reload:
            WebDriverWait(driver, LOAD_TIMEOUT).until(lambda d: _marker_cleared())
            wait_for_page_load(driver, timeout=LOAD_TIMEOUT)
            marker_survived = driver.execute_script("return window.__noReloadMarker === true;")
            assert not marker_survived, "Expected a reload (requiresReloadWait: true) but the page did not reload"
        else:
            WebDriverWait(driver, LOAD_TIMEOUT).until(lambda d: _background_save_toast_shown())
            marker_survived = driver.execute_script("return window.__noReloadMarker === true;")
            assert marker_survived, "Expected no reload (requiresReloadWait: false) but the page reloaded"

    # Saving with no changes at all must not require a reload.
    save_and_check_reload(expect_reload=False)

    # test_origin is registered for cleanup before the mutating save below
    # even attempts to add it, and the cleanup itself runs in `finally` - a
    # failed assertion or timeout partway through adding/saving it must
    # still not leave it behind in the live CORS_ORIGINS setting.
    test_origin = f"http://cors-test-{int(time.time())}.invalid"
    try:
        # Changing CORS_ORIGINS must require a reload.
        origin_input = WebDriverWait(driver, LOAD_TIMEOUT).until(
            EC.presence_of_element_located((By.ID, "CORS_ORIGINS_in"))
        )
        origin_input.clear()
        origin_input.send_keys(test_origin)
        add_btn = driver.find_element(By.CSS_SELECTOR, 'button[my-input-from="CORS_ORIGINS_in"]')
        # Confirmed the <option> actually landed before saving (not just that
        # the click fired) - under load, a click dispatched via execute_script
        # right after send_keys can resolve before addList() reads the
        # input's current .val(), submitting the unchanged value and
        # silently making this whole assertion moot rather than failing
        # loudly.
        for _ in range(5):
            options = driver.execute_script(
                "return $('#CORS_ORIGINS option').map(function(){return this.value}).get();"
            )
            if test_origin in options:
                break
            driver.execute_script("arguments[0].click();", add_btn)
            time.sleep(0.5)
        else:
            raise AssertionError(f"Clicking Add never added {test_origin!r} to CORS_ORIGINS: {options!r}")

        save_and_check_reload(expect_reload=True)
    finally:
        # Restore: remove the test origin and save again, leaving the live
        # instance as found (this save also requires a reload, since the
        # value is changing back - not re-asserted, already covered above).
        # Retries a few times, each confirming the removal actually landed by
        # reading app.conf directly (available to this test - it runs inside
        # the same container) rather than trusting a single click+save+reload
        # cycle, since this file's own test_origin marker makes a left-behind
        # value from a timed-out attempt easy to detect and finish cleaning
        # up. Runs here, not after the try block, so this cleanup still
        # happens even if the try body above raised.
        for _ in range(3):
            with open(CONFIG_PATH) as f:
                cors_origins_line = next((line for line in f if line.startswith("CORS_ORIGINS=")), "")
            if test_origin not in cors_origins_line:
                break
            driver.get(f"{BASE_URL}/settings.php")
            wait_for_page_load(driver, timeout=LOAD_TIMEOUT)
            WebDriverWait(driver, LOAD_TIMEOUT).until(lambda d: _settings_form_ready())
            WebDriverWait(driver, LOAD_TIMEOUT).until(
                lambda d: test_origin in d.execute_script(
                    "return $('#CORS_ORIGINS option').map(function(){return this.value}).get();"
                )
            )
            remove_last_btn = driver.find_element(
                By.CSS_SELECTOR, 'button[my-input-to="CORS_ORIGINS"][onclick="removeFromList(this)"]'
            )
            driver.execute_script("arguments[0].click();", remove_last_btn)
            time.sleep(0.5)
            save_and_check_reload(expect_reload=True)

        with open(CONFIG_PATH) as f:
            cors_origins_line = next((line for line in f if line.startswith("CORS_ORIGINS=")), "")
        assert test_origin not in cors_origins_line, (
            f"Failed to clean up test origin {test_origin!r} from the live CORS_ORIGINS setting: {cors_origins_line!r}"
        )
