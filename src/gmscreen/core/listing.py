"""Folder listings for the scan: one os.scandir per folder (on Windows names, folder flags, sizes and dates come
with the listing, so a cloud or network drive is asked once per folder)."""
import json
import os
from collections import namedtuple

Entry = namedtuple("Entry", "name is_dir mtime size")


class Listing(dict):
    """{name: Entry} for one folder. find() ignores case, like Windows and macOS file names do."""

    def find(self, name):
        e = self.get(name)
        if e is None:
            low = name.lower()
            for k, v in self.items():
                if k.lower() == low:
                    return v
        return e

    def file(self, name):
        e = self.find(name)
        return e if e is not None and not e.is_dir else None

    def folder(self, name):
        e = self.find(name)
        return e if e is not None and e.is_dir else None


def list_dir(path):
    """Listing of a folder, or None when it cannot be read."""
    out = Listing()
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    is_dir = e.is_dir()
                    st = e.stat()
                except OSError:
                    continue
                out[e.name] = Entry(e.name, is_dir, st.st_mtime, 0 if is_dir else st.st_size)
    except OSError:
        return None
    return out


def file_stamp(path):
    """(mtime, size) of a file or folder, or None."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime, (0 if os.path.isdir(path) else st.st_size)


def read_json_entry(path, entry, cache=None):
    """A json file found in a listing, parsed; None if unreadable. With cache ({path: (mtime, size, text)}, kept
    between scans) the file is read again only when its date or size changed."""
    text = None
    if cache is not None and entry is not None:
        hit = cache.get(path)
        if hit and hit[0] == entry.mtime and hit[1] == entry.size:
            text = hit[2]
    if text is None:
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except (OSError, ValueError):
            return None
        if cache is not None and entry is not None:
            cache[path] = (entry.mtime, entry.size, text)
    try:
        return json.loads(text)
    except ValueError:
        return None
