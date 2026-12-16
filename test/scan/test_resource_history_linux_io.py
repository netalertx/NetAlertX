"""Linux IO accounting when file capabilities prevent reading /proc/self/io."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import psutil
import pytest

from server.scan import resource_history as rh

resource = pytest.importorskip("resource")
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux block accounting")


@pytest.fixture
def io_sampler(monkeypatch):
    """Provide deterministic CPU counters and capture sampling errors."""
    process = MagicMock()
    process.cpu_times.return_value = SimpleNamespace(user=1, system=2, children_user=0, children_system=0)
    monkeypatch.setattr(rh.psutil, "Process", lambda: process)
    log = MagicMock()
    monkeypatch.setattr(rh, "mylog", log)
    return process, log


def test_io_denied_uses_linux_block_deltas(monkeypatch, io_sampler):
    """Include reaped children and convert both tick samples to bytes."""
    process, log = io_sampler
    process.io_counters.side_effect = psutil.AccessDenied()
    usage = {
        resource.RUSAGE_SELF: SimpleNamespace(ru_inblock=8, ru_oublock=16),
        resource.RUSAGE_CHILDREN: SimpleNamespace(ru_inblock=0, ru_oublock=8),
    }
    monkeypatch.setattr(resource, "getrusage", usage.__getitem__)

    before = rh.get_process_cpu_times_and_io()
    usage[resource.RUSAGE_SELF].ru_inblock += 8
    usage[resource.RUSAGE_CHILDREN].ru_oublock += 16
    after = rh.get_process_cpu_times_and_io()

    assert before == (3, 4096, 12288)
    assert after == (3, 8192, 20480)
    log.assert_not_called()


def test_unrelated_io_failure_is_still_logged(monkeypatch, io_sampler):
    """Only permission failures should trigger the alternate Linux counters."""
    process, log = io_sampler
    process.io_counters.side_effect = psutil.NoSuchProcess(1)
    usage = MagicMock()
    monkeypatch.setattr(resource, "getrusage", usage)

    assert rh.get_process_cpu_times_and_io() == (3, 0, 0)
    usage.assert_not_called()
    log.assert_called_once()
    assert "NoSuchProcess" in str(log.call_args)
