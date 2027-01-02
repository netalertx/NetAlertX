"""Regression tests for server/utils/atomic_write.py's write_file_atomically() -
the shared temp-file-then-os.replace() publish helper used by both the
app.conf and workflows.json restore paths, so a crash mid-write can never
leave a truncated file and a concurrent reader only ever sees the complete
old content or the complete new content, never a partial one.
"""

import errno
import os
import stat
import tempfile

import pytest

from utils.atomic_write import PublishedButNotSyncedError, backup_existing_file, write_file_atomically


def test_writes_the_full_content(tmp_path):
    """The published file ends up holding exactly the new content."""
    target = tmp_path / "app.conf"
    target.write_text("old content")

    write_file_atomically(str(target), "new content")

    assert target.read_text() == "new content"


def test_applies_mode_to_the_published_file(tmp_path):
    """A given `mode` ends up applied to the final published file."""
    target = tmp_path / "secret.conf"

    write_file_atomically(str(target), "secret stuff", mode=0o600)

    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600


def test_leaves_no_orphan_temp_file_on_success(tmp_path):
    """Only the final published file remains - no leftover temp file."""
    target = tmp_path / "app.conf"
    target.write_text("old content")

    write_file_atomically(str(target), "new content")

    remaining = os.listdir(tmp_path)
    assert remaining == ["app.conf"], f"unexpected leftover files: {remaining}"


def test_failure_to_write_the_temp_file_leaves_the_original_untouched_and_no_orphan(tmp_path, monkeypatch):
    """A failure before the publish step (here, at fsync) leaves the
    original file untouched and no orphaned temp file behind."""
    target = tmp_path / "app.conf"
    target.write_text("original content")

    def _boom(*args, **kwargs):
        """Simulate a write failure at the fsync step."""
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
    real_ntf = tempfile.NamedTemporaryFile

    def _spy_ntf(*args, **kwargs):
        """Record the `dir` kwarg every NamedTemporaryFile() call receives,
        then delegate to the real constructor."""
        seen_dirs.append(kwargs.get("dir"))
        return real_ntf(*args, **kwargs)

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _spy_ntf)

    write_file_atomically(str(target), "new content")

    assert seen_dirs == [str(target.parent)]


def test_falls_back_to_a_direct_write_on_ebusy(tmp_path, monkeypatch):
    """A bind-mounted single file makes os.replace() fail with EBUSY (the
    kernel refuses to relink an active mount point's own directory entry) -
    this must fall back to writing the target directly instead of failing
    the whole restore outright, matching the single-file-bind-mount
    deployment layout docs/MIGRATION.md documents as supported."""
    target = tmp_path / "app.conf"
    target.write_text("old content")

    def _ebusy(*args, **kwargs):
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(os, "replace", _ebusy)

    write_file_atomically(str(target), "new content")

    assert target.read_text() == "new content"
    assert os.listdir(tmp_path) == ["app.conf"], \
        "the EBUSY fallback must not leave its own unused temp file behind"


def test_does_not_fall_back_on_a_non_ebusy_replace_failure(tmp_path, monkeypatch):
    """Only EBUSY is a known, documented, safe-to-fall-back-on cause - any
    other os.replace() failure must propagate as a real error and leave the
    original file untouched, not be silently papered over."""
    target = tmp_path / "app.conf"
    target.write_text("old content")

    def _eperm(*args, **kwargs):
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(os, "replace", _eperm)

    with pytest.raises(OSError):
        write_file_atomically(str(target), "new content")

    assert target.read_text() == "old content"


def test_backup_existing_file_copies_to_dot_bak(tmp_path):
    """An existing target gets copied to "<path>.bak" before a
    restore/import replaces it - a manual-recovery artifact for an
    admin who wants to undo an already-validated, already-published
    restore, independent of write_file_atomically()'s own crash-safety
    guarantee (which is about not corrupting the file on a failed
    write, not about letting someone undo a successful one)."""
    target = tmp_path / "app.conf"
    target.write_text("old content")
    os.chmod(target, 0o640)

    backup_existing_file(str(target))

    backup_path = tmp_path / "app.conf.bak"
    assert backup_path.read_text() == "old content"
    assert stat.S_IMODE(os.stat(backup_path).st_mode) == 0o640


def test_backup_existing_file_is_a_noop_when_nothing_exists_yet(tmp_path):
    """A target with no existing file (e.g. workflows.json before its
    very first import) has nothing to back up - no ".bak" file is
    created, and no error is raised."""
    target = tmp_path / "workflows.json"

    backup_existing_file(str(target))

    assert os.listdir(tmp_path) == []


def test_preserves_the_existing_targets_mode_by_default(tmp_path):
    """Overwriting an existing file with no explicit `mode` keeps that
    file's own current mode - e.g. the bare-metal Debian/Ubuntu installers
    (install/debian12/start.debian12.sh, install/ubuntu24/install.sh) both
    set app.conf/workflows.json group-readable (or world-readable) so
    PHP-FPM, running as a different user than the Python backend there,
    can still read it - tempfile.NamedTemporaryFile()'s own 0o600 default
    would otherwise silently lock PHP out on every restore/import."""
    target = tmp_path / "app.conf"
    target.write_text("old content")
    os.chmod(target, 0o640)

    write_file_atomically(str(target), "new content")

    assert stat.S_IMODE(os.stat(target).st_mode) == 0o640


def test_preserves_the_existing_targets_owner_and_group_by_default(tmp_path, monkeypatch):
    """Overwriting an existing file with no explicit `mode` also copies its
    owner/group onto the replaced file - on the bare-metal installers
    above, app.conf/workflows.json end up group-owned by www-data
    specifically so PHP-FPM can read them; a new temp file's own default
    group (whatever the writing process's primary group is) would
    otherwise silently replace that on every restore/import."""
    target = tmp_path / "app.conf"
    target.write_text("old content")
    existing_stat = os.stat(target)

    chown_calls = []
    monkeypatch.setattr(os, "chown", lambda path, uid, gid: chown_calls.append((uid, gid)))

    write_file_atomically(str(target), "new content")

    assert chown_calls == [(existing_stat.st_uid, existing_stat.st_gid)]


def test_explicit_mode_still_overrides_preserving_the_existing_targets_mode(tmp_path):
    """A caller that passes `mode` explicitly still wins over the existing
    file's own current mode - the preserve-by-default behavior above is
    only the fallback for callers with no opinion of their own."""
    target = tmp_path / "secret.conf"
    target.write_text("old content")
    os.chmod(target, 0o644)

    write_file_atomically(str(target), "new content", mode=0o600)

    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600


def test_new_target_with_no_existing_file_gets_a_readable_default_mode(tmp_path):
    """A target that doesn't exist yet (e.g. workflows.json on a install
    that's never had one imported before) has no prior mode to copy -
    falls back to a group-readable/writable 0o664 instead of
    NamedTemporaryFile()'s own 0o600 default, which would reproduce the
    same PHP-lockout bug on a file's very first write."""
    target = tmp_path / "workflows.json"

    write_file_atomically(str(target), "[]")

    assert stat.S_IMODE(os.stat(target).st_mode) == 0o664


def test_new_target_with_no_existing_file_inherits_the_directorys_group(tmp_path, monkeypatch):
    """Same brand-new-target case as above, but for group ownership: the
    containing directory's own group is applied (its mode bits alone
    don't propagate to a newly-created file without a setgid bit, which
    none of this project's installers set), not the writing process's own
    default primary group."""
    target = tmp_path / "workflows.json"
    dir_gid = os.stat(tmp_path).st_gid

    chown_calls = []
    monkeypatch.setattr(os, "chown", lambda path, uid, gid: chown_calls.append((uid, gid)))

    write_file_atomically(str(target), "[]")

    assert chown_calls == [(-1, dir_gid)]


def test_directory_sync_failure_raises_a_distinguishable_error_after_publishing(tmp_path, monkeypatch):
    """os.replace() succeeding means the new content is already what any
    reader sees - a later directory-fsync failure (durability-only, not
    content-visibility) must be distinguishable from every earlier failure
    mode, since a caller that mirrors this file's content in memory (e.g.
    WorkflowManager.workflows) needs to know the file itself really did
    change, unlike a pre-publish failure where nothing happened at all."""
    target = tmp_path / "workflows.json"
    target.write_text("old content")

    def _boom(fd):
        raise OSError("directory fsync failed")

    real_fsync = os.fsync

    def _fsync_dir_only(fd):
        """Let the temp file's own fsync succeed; only fail the
        directory's fsync (the one opened via os.open(), not via a
        regular file object)."""
        if isinstance(fd, int) and stat.S_ISDIR(os.fstat(fd).st_mode):
            _boom(fd)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", _fsync_dir_only)

    with pytest.raises(PublishedButNotSyncedError):
        write_file_atomically(str(target), "new content")

    # The rename already happened before the directory-fsync step ran -
    # the file must hold the new content despite the raised error, and no
    # temp file is left behind (os.replace() already consumed it).
    assert target.read_text() == "new content"
    assert os.listdir(tmp_path) == ["workflows.json"]


def test_syncs_the_containing_directory_after_replace(tmp_path, monkeypatch):
    """Syncing the temp file's own contents doesn't persist the renamed
    directory entry itself - the containing directory must be fsynced too,
    or a power loss right after a "successful" replace could still lose
    the rename."""
    target = tmp_path / "app.conf"
    target.write_text("old content")

    synced_is_dir = []
    real_fsync = os.fsync

    def _spy_fsync(fd):
        # Checked inside the spy, before the real call - the temp file's own
        # fd is closed immediately after its fsync, and the directory fd is
        # closed right after its own, so fstat()ing either one after
        # write_file_atomically() has already returned would just raise
        # "Bad file descriptor" instead of answering the question.
        synced_is_dir.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", _spy_fsync)

    write_file_atomically(str(target), "new content")

    assert any(synced_is_dir), "no fsync call targeted the containing directory"
