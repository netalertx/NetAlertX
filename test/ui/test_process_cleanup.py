#!/usr/bin/env python3
"""
Regression test for force_kill_process_tree() - the safety net the driver
fixture (conftest.py) runs after driver.quit(), added after the exact
leak pattern it guards against (a surviving chromedriver/chrome process
tree from one test bleeding into later ones) was confirmed to break real
CI runs, not just a repeatedly-rerun local devcontainer.
"""

import subprocess
import sys
import time
from unittest.mock import patch

import psutil
import pytest

from .test_helpers import capture_process_tree, force_kill_process_tree, kill_process_tree


def _spawn_process_tree():
    """Start a parent process that spawns one child, neither of which
    exits on their own - standing in for a chromedriver service process and
    the chrome instance it manages, both still running past where
    driver.quit() alone would have ended them."""
    parent = subprocess.Popen(
        [sys.executable, "-c", (
            "import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "time.sleep(60)"
        )]
    )
    # Give the parent a moment to actually spawn its own child before the
    # test looks for it.
    deadline = time.time() + 5
    child_pid = None
    while time.time() < deadline:
        try:
            children = psutil.Process(parent.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            children = []
        if children:
            child_pid = children[0].pid
            break
        time.sleep(0.1)
    assert child_pid is not None, "test setup error: parent process never spawned its own child"
    return parent.pid, child_pid


def _is_dead_or_zombie(pid):
    """True if *pid* is gone, or a zombie - dead and consuming essentially
    no real resources (no CPU, no memory, no open file descriptors - those
    are released at process death; only the exit-status PID-table entry
    lingers) even though it still technically "exists". A container whose
    PID 1 doesn't reap reparented orphans (confirmed true of this
    project's own production Dockerfile, ENTRYPOINT ["/bin/bash",
    "/entrypoint.sh"], no init/tini) can never make a killed grandchild's
    PID fully disappear - only its own real parent calling wait() can do
    that, and once its immediate parent (e.g. chromedriver) is also dead,
    nothing left in the tree still legitimately is that parent. Treating
    this as a pass, not a failure, is what makes this test meaningful in
    exactly the environment the function exists to help - a strict
    not-pid_exists() assertion would be un-passable there regardless of
    whether the kill itself actually worked."""
    if not psutil.pid_exists(pid):
        return True
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_force_kill_process_tree_kills_parent_and_child():
    """Both the parent and its child must be dead afterward - killed (no
    longer running/consuming resources), whether or not their PID-table
    entries are ever actually reaped (see _is_dead_or_zombie's own
    docstring for why that distinction matters here). This is the exact
    shape a chromedriver (parent) + chrome (child) pair takes."""
    parent_pid, child_pid = _spawn_process_tree()
    assert psutil.pid_exists(parent_pid)
    assert psutil.pid_exists(child_pid)

    force_kill_process_tree(parent_pid)

    assert _is_dead_or_zombie(parent_pid), "parent process is still running after force_kill_process_tree()"
    assert _is_dead_or_zombie(child_pid), "child process is still running after force_kill_process_tree()"


def test_force_kill_process_tree_on_already_dead_pid_does_not_raise():
    """A PID that's already gone by the time cleanup runs (the common case
    when driver.quit() succeeded cleanly on its own) must be a silent
    no-op, not an exception that would mask the real test result in
    teardown."""
    parent = subprocess.Popen([sys.executable, "-c", "pass"])
    parent.wait()
    assert not psutil.pid_exists(parent.pid)

    force_kill_process_tree(parent.pid)  # must not raise


def test_force_kill_process_tree_respects_timeout_without_hanging():
    """Must return promptly even if some descendant is unusually slow to
    die - a teardown helper that can itself hang would be worse than the
    problem it's fixing."""
    parent_pid, _ = _spawn_process_tree()
    start = time.time()
    force_kill_process_tree(parent_pid, timeout=3)
    elapsed = time.time() - start
    assert elapsed < 10, f"force_kill_process_tree() took {elapsed:.1f}s, expected well under its own timeout budget"


def test_capture_before_exit_still_cleans_up_a_child_after_the_parent_is_gone():
    """The exact bug a stale, post-quit() PID lookup hits: once the parent
    (the chromedriver service) has already exited, a lookup by its old PID
    can't discover children that survived it - they're reparented the
    moment the parent is gone, invisible to psutil.Process(old_pid).children().
    Capturing the tree while the parent is still running, then killing the
    captured handles afterward, must still reach the child even though the
    parent is already dead by the time kill_process_tree() actually runs -
    this is what a driver fixture's teardown now does (capture, then
    driver.quit(), then kill the capture), not capture-after-quit."""
    parent_pid, child_pid = _spawn_process_tree()
    # Independent handles, retained before any assertion below can fail -
    # registered so a failure partway through (e.g. the capture assertion)
    # still kills both spawned processes in `finally`, rather than leaving
    # them running for the rest of this test's own 60s sleep. Deliberately
    # not routed through kill_process_tree() (the function under test):
    # cleanup must not depend on the thing being tested actually working.
    independent_handles = [psutil.Process(parent_pid), psutil.Process(child_pid)]
    try:
        captured = capture_process_tree(parent_pid)
        assert len(captured) == 2

        # Simulate driver.quit() succeeding at stopping the service process
        # itself (the common case) while the child it managed survives, same
        # as a stuck renderer surviving chromedriver's own shutdown.
        psutil.Process(parent_pid).kill()
        psutil.wait_procs([psutil.Process(parent_pid)], timeout=3)
        assert not psutil.pid_exists(parent_pid), "test setup error: parent did not exit"
        assert psutil.pid_exists(child_pid), "test setup error: child exited on its own"

        kill_process_tree(captured)

        assert _is_dead_or_zombie(child_pid), "child survived kill_process_tree() despite being captured before the parent exited"
    finally:
        for p in independent_handles:
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(independent_handles, timeout=3)


def test_capture_process_tree_tolerates_the_parent_exiting_during_enumeration():
    """children() can raise NoSuchProcess if the parent exits after
    psutil.Process(pid) succeeds but before children() returns - confirmed
    reproducible (psutil's own children() calls Process(self.pid).create_time()
    internally before its NoSuchProcess handling). capture_process_tree()
    runs from fixture teardown and must not let that escape and mask the
    real test result."""
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        with patch.object(psutil.Process, "children", side_effect=psutil.NoSuchProcess(parent.pid)):
            result = capture_process_tree(parent.pid)
        assert len(result) == 1, "the already-captured parent handle itself must still be returned"
        assert result[0].pid == parent.pid
    finally:
        parent.kill()
        parent.wait()


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))
