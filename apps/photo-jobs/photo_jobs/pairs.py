"""Live Photos: a still and the short clip Apple saves beside it (IMG_1234.HEIC + IMG_1234.MOV).

The two files are one photo. They must be dated together, named alike and filed together, or
Immich shows a still with no motion and cleanup can leave a clip with nothing to play against.
The link is the folder and the name apart from its extension, which is how Apple exports them;
a pair whose halves were renamed apart is no longer recognisable and is treated as two files.

Amazon Photos downloads the clip as IMG_1234.mov.qt beside IMG_1234.heic. That is the same pair:
`.mov.qt` (and a bare `.qt`) is a clip's extension here, and it is filed as `.mov`, the name
Immich and every player know it by.

Google Takeout gives the clip as IMG_1234.MP4 beside IMG_1234.HEIC (or .JPG). That is the same pair
too, and stays .MP4: Immich links it to its still by name, as it does a .MOV.
"""
import os

STILLS = ('.heic', '.heif', '.jpg', '.jpeg')
CLIPS = ('.mov', '.mov.qt', '.qt', '.mp4')


def split(path):
    """(everything before the extension, the extension) like os.path.splitext, with Amazon's
    `.mov.qt` as one extension: IMG_1.mov.qt -> ('IMG_1', '.mov.qt')."""
    stem, ext = os.path.splitext(path)
    if ext.lower() == '.qt' and stem.lower().endswith('.mov'):
        return stem[:-4], stem[-4:] + ext
    return stem, ext


def filed(path):
    """(stem, extension) a file is filed under: a QuickTime clip named .qt or .mov.qt becomes .mov."""
    stem, ext = split(path)
    return stem, ('.mov' if ext.lower() in ('.qt', '.mov.qt') else ext)


def pairs(paths):
    """{clip: still} for every pair among `paths`. A name with two stills (IMG_1.HEIC and
    IMG_1.JPG) is ambiguous, so it pairs with neither."""
    stills = {}
    for p in paths:
        stem, ext = split(p)
        if ext.lower() in STILLS:
            stills.setdefault(stem.lower(), []).append(p)
    out = {}
    for p in paths:
        stem, ext = split(p)
        if ext.lower() in CLIPS and len(stills.get(stem.lower(), ())) == 1:
            out[p] = stills[stem.lower()][0]
    return out


def partner(path):
    """The other half of `path` on disk, or None. Matched against the folder's real names, so a
    case-insensitive filesystem cannot make IMG_1.mov and IMG_1.MOV look like two files."""
    folder, name = os.path.split(path)
    stem, ext = split(name)
    want = STILLS if ext.lower() in CLIPS else CLIPS if ext.lower() in STILLS else ()
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    found = [n for n in names if split(n)[0].lower() == stem.lower()
             and split(n)[1].lower() in want]
    return os.path.join(folder, found[0]) if len(found) == 1 else None


def partners(paths):
    """{path: its other half} for every path in `paths` that has one on disk, listing each folder
    once. partner() for a path at a time lists the folder every time, which is minutes for a
    library's worth of files."""
    by_folder, found = {}, {}
    for path in paths:
        by_folder.setdefault(os.path.dirname(path), []).append(path)
    for folder, members in by_folder.items():
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        stems = {}
        for n in names:
            stem, ext = split(n)
            stems.setdefault(stem.lower(), []).append(ext.lower())
        index = {}
        for n in names:
            stem, ext = split(n)
            index.setdefault((stem.lower(), ext.lower()), []).append(n)
        for path in members:
            stem, ext = split(os.path.basename(path))
            ext = ext.lower()
            want = STILLS if ext in CLIPS else CLIPS if ext in STILLS else ()
            hits = [n for e in want for n in index.get((stem.lower(), e), ())]
            if len(hits) == 1:
                found[path] = os.path.join(folder, hits[0])
    return found
