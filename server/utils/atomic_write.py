"""Shared atomic file-publish helper for config-style files that must never
be observed half-written by a concurrent reader (app.conf, workflows.json).
"""

import errno
import os
import shutil
import stat
import tempfile


def backup_existing_file(path):
    """Copy `path` to `path + ".bak"` if `path` currently exists,
    preserving its mode (shutil.copy2()) - a manual-recovery artifact
    for an admin who wants to undo an already-validated,
    already-published restore/import, independent of
    write_file_atomically()'s own crash-safety guarantee (which already
    ensures the existing file is left untouched if the write itself
    fails, so this isn't needed for that case). No-op if `path` doesn't
    exist yet - there's nothing to back up before a file's very first
    write.
    """
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")


class PublishedButNotSyncedError(OSError):
    """Raised by write_file_atomically() specifically when os.replace()
    itself already succeeded - `path` already holds the new content, and
    any reader opening it from here on sees that, not the old content -
    but the follow-up directory fsync (durability against a power loss
    immediately after, not content-visibility) then failed. Distinct from
    every other failure this function can raise (all of which mean
    nothing was published at all), so a caller that keeps its own
    in-memory mirror of this file's content (e.g.
    WorkflowManager.workflows) knows it must still update that mirror to
    match, even though the call raised."""


#: Fallback mode for a target with no prior file to copy permissions from
#: (see write_file_atomically()'s own docstring) - group-read/write rather
#: than tempfile.NamedTemporaryFile()'s own 0o600 default, matching the
#: "not owner-only" intent of every real installer this project ships,
#: without hardcoding any one of their specific choices (0o600 would lock
#: PHP-FPM out; world-writable, which the Debian installer itself uses,
#: is more permissive than this code needs to assume on a brand-new file
#: with no existing convention of its own to preserve).
_NEW_FILE_FALLBACK_MODE = 0o664


def write_file_atomically(path, content, mode=None):
    """Publish `content` as `path`'s complete content, atomically.

    Writes to a temp file in the same directory as `path` (os.replace() is
    only atomic across a rename within the same filesystem, and a config
    directory is frequently its own mount/volume), flushes and fsyncs it,
    then os.replace()s it over `path` - a concurrent reader only ever sees
    the complete old file or the complete new one, never a truncated one
    (unlike opening `path` directly with mode "w", which truncates in
    place first). Also fsyncs the containing directory after the replace -
    syncing the temp file's own contents doesn't persist the renamed
    directory entry itself, so a power loss right after a "successful"
    replace could still lose it without this.

    Permissions on the published file: if `mode` is given explicitly, it
    always wins. Otherwise, when `path` already has a file at it, the
    published file copies that file's own current mode, owner and group -
    never a fixed value - since forcing one here can silently break a
    deployment's own already-working setup. Concretely: the bare-metal
    Debian/Ubuntu installers (install/debian12/start.debian12.sh,
    install/ubuntu24/install.sh) both run the Python backend as root but
    PHP-FPM as www-data, and both explicitly chgrp the config directory
    (and therefore app.conf/workflows.json) to www-data so PHP can still
    read what the backend writes - forcing a fixed, owner-only mode on
    every restore/import would silently lock PHP out of a file it could
    read a moment before, breaking the legacy UI (including login,
    front/php/templates/security.php) until an operator fixes permissions
    from a shell. When `path` has no existing file at all (e.g.
    workflows.json before its very first import on a fresh install),
    there's no prior mode/owner/group to copy - falls back to
    _NEW_FILE_FALLBACK_MODE and the containing directory's own group
    (a brand-new file doesn't inherit its directory's group automatically
    without a setgid bit, which none of this project's installers set;
    the directory's own group is the closest available signal for what
    group should be able to read it).

    Falls back to writing `path` directly only when os.replace() itself
    fails with EBUSY - the error Linux returns when `path` is itself a
    bind-mounted single file (docs/MIGRATION.md's "Example 2: Mapping
    files" pattern, a supported deployment layout also handled this same
    way by front/php/server/util.php's own saveSettings()): the kernel
    refuses to relink an active mount point's own directory entry, so no
    rename-based approach can ever work there. This branch needs no
    permission handling of its own - it opens the existing path in place
    rather than replacing its inode, so the file's mode/owner/group are
    whatever they already were. Any other failure (not EBUSY) propagates
    as a real error instead of silently falling back, since only this one
    specific, known, already-documented cause should ever trigger the
    less-safe direct write.

    Cleans up the temp file on any failure before the replace; raises on
    failure rather than returning a status, since the caller already knows
    what it tried to write and what file it was writing to.
    """
    directory = os.path.dirname(path) or "."
    tmp = tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False)
    published = False
    try:
        tmp.write(content)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp.close()

        if mode is not None:
            os.chmod(tmp.name, mode)
        else:
            try:
                existing = os.stat(path)
            except FileNotFoundError:
                os.chmod(tmp.name, _NEW_FILE_FALLBACK_MODE)
                try:
                    os.chown(tmp.name, -1, os.stat(directory).st_gid)
                except PermissionError:
                    # Best-effort only - the chmod above already provides
                    # the intended read access regardless of which group
                    # actually ends up owning the file.
                    pass
            else:
                os.chmod(tmp.name, stat.S_IMODE(existing.st_mode))
                try:
                    os.chown(tmp.name, existing.st_uid, existing.st_gid)
                except PermissionError:
                    # Best-effort only, same reasoning as above - e.g. a
                    # non-root writer can't always chown to another uid.
                    pass

        try:
            os.replace(tmp.name, path)
        except OSError as e:
            if e.errno != errno.EBUSY:
                raise
            # path is a bind-mounted single file - fall back to writing it
            # directly, reintroducing that deployment shape's own
            # pre-existing TOCTOU window (an existing cost for it already,
            # not a new regression) rather than failing the write outright.
            # tmp itself was never the file that ends up published on this
            # branch (the direct write below never consumes it via rename),
            # so it's cleaned up unconditionally here rather than left for
            # the finally block, which only runs its own cleanup when
            # `published` is still False.
            with open(path, "w") as direct:
                direct.write(content)
                direct.flush()
                os.fsync(direct.fileno())
            os.unlink(tmp.name)
            published = True
            return

        # The rename above already succeeded - `path` already holds the
        # new content from here on, regardless of what happens next.
        # `published` stays False until the directory-fsync below
        # succeeds too, but a failure here must raise a type distinct
        # from every earlier one (see PublishedButNotSyncedError's own
        # docstring), not the same plain OSError a pre-rename failure
        # raises.
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            try:
                os.fsync(dir_fd)
            except OSError as e:
                raise PublishedButNotSyncedError(*e.args) from e
        finally:
            os.close(dir_fd)

        published = True
    finally:
        if not published:
            if not tmp.closed:
                try:
                    tmp.close()
                except OSError:
                    pass
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
