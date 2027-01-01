"""Regression tests for server/utils/atomic_write.py's write_file_atomically() -
the shared temp-file-then-os.replace() publish helper used by both the
app.conf and workflows.json restore paths, so a crash mid-write can never
leave a truncated file and a concurrent reader only ever sees the complete
old content or the complete new content, never a partial one.
"""

import os
import stat

import pytest

from utils.atomic_write import write_file_atomically


def test_writes_the_full_content(tmp_path):
    target = tmp_path / "app.conf"
    target.write_text("old content")

    write_file_atomically(str(target), "new content")

    assert target.read_text() == "new content"


def test_applies_mode_to_the_published_file(tmp_path):
    target = tmp_path / "secret.conf"

    write_file_atomically(str(target), "secret stuff", mode=0o600)

    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600


def test_leaves_no_orphan_temp_file_on_success(tmp_path):
    target = tmp_path / "app.conf"
    target.write_text("old content")

    write_file_atomically(str(target), "new content")

    remaining = os.listdir(tmp_path)
    assert remaining == ["app.conf"], f"unexpected leftover files: {remaining}"


def test_failure_to_write_the_temp_file_leaves_the_original_untouched_and_no_orphan(tmp_path, monkeypatch):
    target = tmp_path / "app.conf"
    target.write_text("original content")

    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", _boom)

    with pytest.raises(OSError):
        write_file_atomically(str(target), "new content")

    assert target.read_text() == "original content"
    remaining = os.listdir(tmp_path)
    assert remaining == ["app.conf"], f"unexpected leftover temp file: {remaining}"


def test_writes_into_the_same_directory_as_the_target(tmp_path, monkeypatch):
    """The temp file must live in $path's own directory, not the system temp
    dir - os.replace() is only atomic across a rename within the same
    filesystem, and a config directory is frequently its own mount/volume."""
    target = tmp_path / "subdir" / "app.conf"
    target.parent.mkdir()
    target.write_text("old content")

    seen_dirs = []
    import tempfile as tempfile_module
    real_ntf = tempfile_module.NamedTemporaryFile

    def _spy_ntf(*args, **kwargs):
        seen_dirs.append(kwargs.get("dir"))
        return real_ntf(*args, **kwargs)

    monkeypatch.setattr(tempfile_module, "NamedTemporaryFile", _spy_ntf)

    write_file_atomically(str(target), "new content")

    assert seen_dirs == [str(target.parent)]
