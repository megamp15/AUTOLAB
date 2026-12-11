"""Read-only directory pages and staged browser uploads for the NAS media share."""
import hashlib
import os
import re
import stat
import threading
import time
from collections import OrderedDict

from . import core, previews

CHUNK_SIZE = 8 << 20
MAX_UPLOAD = 32 << 30
STAGING = '.photo-jobs-uploads'
UPLOAD_ID = re.compile(r'[a-f0-9]{32}')
SIDECARS = {'.xmp', '.json', '.aae', '.thm', '.lrv', '.srt'}
_UPLOAD_LOCK = threading.Lock()
_stage_cleanup = 0


def visible(name):
    return not name.startswith('.') and name not in core.SKIP


def media_path(cfg, rel):
    path = cfg.abs(rel)
    parts = cfg.rel(path).split(os.sep)
    if path != cfg.root and not all(visible(part) for part in parts):
        raise ValueError('hidden media path')
    # The family share is a mount, not a symlink. Do not follow links out of the share.
    root = os.path.realpath(cfg.root)
    resolved = os.path.realpath(path)
    if os.path.commonpath((root, resolved)) != root:
        raise ValueError('outside the media folder')
    return path


class DirectoryCache:
    """Cache bounded, shallow directory listings. Only a page goes over the network."""

    def __init__(self):
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def read(self, cfg, rel, offset=0, limit=120, q='', ext='', fresh=False):
        path = media_path(cfg, rel)
        stat = os.stat(path)
        key = (path, stat.st_mtime_ns, stat.st_ctime_ns)
        now = time.monotonic()
        with self.lock:
            cached = self.entries.pop(key, None)
            if cached and not fresh and now - cached[0] < 15:
                self.entries[key] = cached
            else:
                cached = None
        if cached:
            folders, files = cached[1:]
        else:
            folders, files = [], []
            def file_row(path, name, st):
                return {'path': cfg.rel(path), 'name': name, 'size': st.st_size, 'modified': st.st_mtime,
                        'version': str(st.st_mtime_ns), 'media': core.is_media(name),
                        'type': previews.ext(name).lstrip('.') or 'file'}

            inbox = path == cfg.abs(core.LOOSE[0])
            with os.scandir(path) as entries:
                for entry in entries:
                    if not visible(entry.name):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            folders.append({'path': cfg.rel(entry.path), 'name': entry.name})
                        elif not inbox and entry.is_file(follow_symlinks=False):
                            files.append(file_row(entry.path, entry.name, entry.stat(follow_symlinks=False)))
                    except FileNotFoundError:
                        continue
            if inbox:
                # Inbox opens as a photo gallery even when uploads are in their own folders.
                for folder, dirs, names in os.walk(path):
                    dirs[:] = [d for d in dirs if visible(d) and not d.lower().endswith(core.PACKAGES)]
                    for name in names:
                        if not visible(name) or not core.is_media(name):
                            continue
                        child = os.path.join(folder, name)
                        try:
                            st = os.stat(child, follow_symlinks=False)
                            if not os.path.islink(child):
                                files.append(file_row(child, name, st))
                        except FileNotFoundError:
                            continue
            folders.sort(key=lambda row: (row['name'].casefold(), row['name']))
            files.sort(key=lambda row: (-row['modified'], row['path']))
            with self.lock:
                self.entries[key] = (now, folders, files)
                while len(self.entries) > 16:
                    self.entries.popitem(last=False)
        q = q.casefold().strip()
        matching = [row for row in files if q in row['name'].casefold() and
                    (not ext or row['type'] == ext)]
        types = sorted({row['type'] for row in files})
        return {'folders': [row for row in folders if q in row['name'].casefold()], 'types': types,
                'total': len(matching), 'files': matching[offset:offset + limit]}


def _upload_paths(cfg, batch, name):
    if not UPLOAD_ID.fullmatch(batch):
        raise ValueError('invalid upload batch')
    if (not visible(name) or '/' in name or '\\' in name or
            any(ord(char) < 32 for char in name) or len(os.fsencode(name)) > 255 or
            not (core.is_media(name) or previews.ext(name) in SIDECARS | {'.zip'})):
        raise ValueError('choose a photo, video, sidecar or ZIP with a valid filename')
    inbox = media_path(cfg, core.LOOSE[0])
    stage = os.path.join(inbox, STAGING)
    dest = media_path(cfg, f'{"/".join(core.LOOSE)}/Upload {batch}')
    key = hashlib.sha256(name.encode()).hexdigest()
    return stage, os.path.join(stage, f'{batch}-{key}.part'), dest


def upload_chunk(cfg, batch, name, offset, size, chunk):
    """Only publish a completed file. Keep the original name for Live Photos and sidecars."""
    if not (0 <= offset < size <= MAX_UPLOAD and 0 < len(chunk) <= min(CHUNK_SIZE, size - offset)):
        raise ValueError('invalid upload size or offset')
    stage, part, dest = _upload_paths(cfg, batch, name)
    target = os.path.join(dest, name)
    global _stage_cleanup
    with _UPLOAD_LOCK:
        os.makedirs(stage, mode=0o700, exist_ok=True)
        if os.path.islink(stage) or os.path.lexists(target):
            raise FileExistsError('a file with this name is already in the upload batch')
        now = time.time()
        if now - _stage_cleanup > 3600:
            with os.scandir(stage) as entries:
                for entry in entries:
                    if entry.name.endswith('.part') and entry.is_file(follow_symlinks=False) and now - entry.stat().st_mtime > 86400:
                        os.unlink(entry.path)
            _stage_cleanup = now
        if offset == 0:
            with open(part, 'xb'):
                pass
        with open(part, 'r+b') as out:
            if out.seek(0, os.SEEK_END) != offset:
                raise ValueError('upload offset does not match the staged file')
            try:
                out.write(chunk)
                out.flush()
                if offset + len(chunk) < size:
                    return {'received': offset + len(chunk)}
                parent = os.path.dirname(dest)
                os.makedirs(parent, exist_ok=True)
                owner = os.stat(parent)
                try:
                    os.mkdir(dest, stat.S_IMODE(owner.st_mode))
                    if os.geteuid() == 0:
                        os.chown(dest, owner.st_uid, owner.st_gid)
                except FileExistsError:
                    pass
                if os.geteuid() == 0:
                    os.fchown(out.fileno(), owner.st_uid, owner.st_gid)
                os.fchmod(out.fileno(), owner.st_mode & 0o666)
                os.fsync(out.fileno())
                os.link(part, target)
            except OSError:
                out.seek(offset)
                out.truncate()
                raise
        os.unlink(part)
    return {'received': size, 'path': cfg.rel(target)}


def cancel_upload(cfg, batch, name):
    _, part, _ = _upload_paths(cfg, batch, name)
    with _UPLOAD_LOCK:
        try:
            os.unlink(part)
        except FileNotFoundError:
            pass
