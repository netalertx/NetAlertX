"""Shared atomic file-publish helper for config-style files that must never
be observed half-written by a concurrent reader (app.conf, workflows.json).
"""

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
    mode "w", which truncates in place first). Cleans up the temp file on
    any failure before the replace; raises on failure rather than returning
    a status, since the caller already knows what it tried to write and
    what file it was writing to.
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

        os.replace(tmp.name, path)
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
