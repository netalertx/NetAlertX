"""Shared atomic file-publish helper for config-style files that must never
be observed half-written by a concurrent reader (app.conf, workflows.json).
"""

import errno
import os
import tempfile


def write_file_atomically(path, content, mode=None):
    """Publish `content` as `path`'s complete content, atomically.

    Writes to a temp file in the same directory as `path` (os.replace() is
    only atomic across a rename within the same filesystem, and a config
    directory is frequently its own mount/volume), flushes and fsyncs it,
    chmods it if `mode` is given, then os.replace()s it over `path` - a
    concurrent reader only ever sees the complete old file or the complete
    new one, never a truncated one (unlike opening `path` directly with
    mode "w", which truncates in place first). Also fsyncs the containing
    directory after the replace - syncing the temp file's own contents
    doesn't persist the renamed directory entry itself, so a power loss
    right after a "successful" replace could still lose it without this.

    Falls back to writing `path` directly only when os.replace() itself
    fails with EBUSY - the error Linux returns when `path` is itself a
    bind-mounted single file (docs/MIGRATION.md's "Example 2: Mapping
    files" pattern, a supported deployment layout also handled this same
    way by front/php/server/util.php's own saveSettings()): the kernel
    refuses to relink an active mount point's own directory entry, so no
    rename-based approach can ever work there. Any other failure (not
    EBUSY) propagates as a real error instead of silently falling back,
    since only this one specific, known, already-documented cause should
    ever trigger the less-safe direct write.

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

        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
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
