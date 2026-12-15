#!/usr/bin/env python3
"""Run Photo Jobs on a made-up library, to see and click through it locally.

    python3 apps/photo-jobs/dev/demo.py [folder] [port]

Builds a library under `folder` (default: a temp dir) with Live Photos, events, duplicates, an
event whose name disagrees with its photos, a few photos with no date, a trip to Tokyo (some filed, some
in the inbox) and a few screenshots and saved pictures, then serves the page.
Dates come from the stand-in exiftool and the Immich trash from a stand-in Immich, so no real photos,
ExifTool or Immich are needed. Run it again on
the same folder to start from where you left off; delete the folder to start over.
"""
import json
import os
import random
import stat
import sys
import tempfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

root = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix='photo-demo-'))
port = sys.argv[2] if len(sys.argv) > 2 else '8099'
media, state, tools = root / 'media', root / 'state', root / 'bin'
for d in (media, state, tools):
    d.mkdir(parents=True, exist_ok=True)

dates_file = root / 'dates.json'
if not dates_file.exists():
    rng, dates = random.Random(7), {}

    def put(rel, data, month=None):
        p = media / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        if month:
            dates[rel] = month

    def png(tag, w=160, h=120):   # a real picture whose colours come from the tag, the same bytes for the same tag
        import hashlib, struct, zlib
        r0, g0, b0 = hashlib.sha1(tag.encode()).digest()[:3]
        raw = b''.join(b'\x00' + b''.join(bytes(((r0 + 2 * x + y) % 256, (g0 + 2 * y) % 256, (b0 + x) % 256)) for x in range(w)) for y in range(h))
        chunk = lambda kind, body: struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
        return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')

    def blob(tag, n=2048):   # distinct, sized bytes, so size and hash comparisons are real
        return png(tag) if n == 2048 else (tag.encode() + rng.randbytes(n))[:n]

    # already in the library
    for m, name in (('2025-05', 'IMG_2001'), ('2025-06', 'IMG_2044'), ('2025-06', 'IMG_2045')):
        y, mo = m.split('-')
        put(f'library/{y}/{mo}/{name}.HEIC', blob(name), m)
    put('library/2025/06/Lake_weekend/IMG_2100.JPG', b'lake-photo' * 300, '2025-06')
    put('library/2025/06/Lake_weekend/IMG_2101.JPG', b'lake-photo-2' * 300, '2025-06')
    put('library/2025/06/Not_scanned_yet/IMG_2200.JPG', blob('not-scanned'), '2025-06')
    put('library/2025/07/Beach_trip/IMG_5000.JPG', blob('album-beach-0'), '2025-07')
    put('library/2025/07/Beach_trip/IMG_5001.JPG', blob('album-beach-1'), '2025-07')
    put('library/2025/06/IMG_2100.JPG', b'lake-photo' * 300, '2025-06')   # the same photo, loose
    # the same photos kept twice: once in a Trip folder, once in a Backup folder (bulk choices)
    for m in range(1, 7):
        for i in range(2):
            data = blob(f'twice{m}{i}')
            # Keep duplicate-review examples outside YYYY/MM/<event>, so the
            # Albums tab shows only actual event-folder examples.
            put(f'library/_duplicates/Trip_{m}/IMG_{m}{i}.JPG', data, f'2024-{m:02d}')
            put(f'library/_duplicates/Backup/{m:02d}/IMG_{m}{i}.JPG', data, f'2024-{m:02d}')
    # loose uploads
    n = 3100
    for m in ('2025-06', '2025-06', '2025-07', '2025-07', '2025-07', '2025-08', '2025-09', '2025-09'):
        put(f'_inbox/loose/IMG_{n}.JPG', blob(f'loose{n}'), m)
        n += 1
    for i in range(6):   # Live Photos: the clip's own clock is a day-boundary off in two of them
        stem = f'IMG_{4000 + i}'
        month = '2025-07' if i < 4 else '2025-08'
        put(f'_inbox/loose/{stem}.HEIC', blob(stem), month)
        put(f'_inbox/loose/{stem}.MOV', blob(stem + 'v', 6000), month if i % 3 else '2025-09')
    # a phone folder copied into the inbox as it is, with real times: a two-day trip and an evening (Moments)
    for day, hours in (('2025:08:14', (9, 10, 12, 15, 18)), ('2025:08:15', (8, 11, 13)), ('2025:08:20', (20,))):
        for h in hours:
            for k in range(3):
                name = f'PXL_{day.replace(":", "")}_{h:02d}{k}'
                put(f'_inbox/Pixel/{name}.jpg', blob(name), f'{day} {h:02d}:{10 * k:02d}:00')
    put('_inbox/loose/IMG_2044.HEIC', (media / 'library/2025/06/IMG_2044.HEIC').read_bytes(), '2025-06')   # already have it
    put('_inbox/loose/scan_0001.jpg', blob('scan1'))
    put('_inbox/loose/scan_0002.jpg', blob('scan2'))
    put('_inbox/loose/IMG_3500.JPG', b'lake-photo' * 300, '2025-06')                                          # and this one
    put('_inbox/loose/notes.txt', 'not a photo')
    # set aside earlier because no date is stored inside them
    put('_no_date/_inbox/loose/IMG_20230614_101010.jpg', blob('nd1'))
    put('_no_date/_inbox/loose/Screenshot 2022-11-03 at 9.41.02.png', blob('nd2'))
    put('_no_date/_inbox/loose/Scans/scan_0001.jpg', blob('nd3'))
    put('_no_date/_inbox/loose/Scans/scan_0002.jpg', blob('nd4'))
    put('_no_date/_inbox/loose/Scans/clip_0003.mov', blob('nd5', 6000))
    put('_no_date/_inbox/loose/176971082174389512.JPG', blob('nd6'))
    # events
    for i in range(14):
        put(f'_inbox/events/Beach_trip/IMG_{5000 + i}.JPG', blob(f'beach{i}'), '2025-07')
    for i in range(3):
        put(f'_inbox/events/Beach_trip/IMG_{5100 + i}.MOV', blob(f'beachv{i}', 5000), '2025-07')
    for i in range(5):
        put(f'_inbox/events/Road_trip/DSC_{i}.JPG', blob(f'road{i}'), '2025-05')
    for i in range(7):
        put(f'_inbox/events/Road_trip/DSC_{10 + i}.JPG', blob(f'roadb{i}'), '2025-06')
    for i in range(4):
        put(f'_inbox/events/2025-03 Birthday/IMG_{6000 + i}.JPG', blob(f'bday{i}'), '2025-04')
    put('_inbox/events/Receipts/r1.jpg', blob('r1'))   # an event with nothing to date it by
    # where photos were taken and what made them: at home on twelve days, four days in Tokyo already filed
    # by month with one more evening still in the inbox, and things that are not photos at all
    looks, HOME, TOKYO = {}, {'lat': 29.76, 'lon': -95.37}, {'lat': 35.68, 'lon': 139.76}
    for d in range(1, 13):
        put(f'library/2025/05/HOME_{d:02d}.JPG', blob(f'home{d}'), f'2025:05:{d:02d} 10:00:00')
        looks[f'library/2025/05/HOME_{d:02d}.JPG'] = HOME
    for i in range(28):
        put(f'library/2025/09/TYO_{i:02d}.JPG', blob(f'tyo{i}'), f'2025:09:{27 + i % 4:02d} {9 + i % 8:02d}:{i:02d}:00')
        looks[f'library/2025/09/TYO_{i:02d}.JPG'] = TOKYO
    for i in range(3):
        put(f'_inbox/Pixel/TYO_night_{i}.jpg', blob(f'tyon{i}'), f'2025:09:28 21:0{i}:00')
        looks[f'_inbox/Pixel/TYO_night_{i}.jpg'] = TOKYO
    for i in range(50):                  # a trip to two places, offered as Split by place
        rel, cusco = f'library/2025/11/2025_11_Peru/PERU_{i:02d}.JPG', i < 26
        put(rel, blob(f'peru{i}'), f'2025:11:{"03" if cusco else "09"} 1{i % 10}:{i:02d}:00')
        looks[rel] = {'lat': -13.52, 'lon': -71.97} if cusco else {'lat': -12.06, 'lon': -77.04}
    for rel, when, look in (('_inbox/Pixel/Screenshot_20250810-101500.png', '2025:08:10 10:15:00', {'model': '', 'w': 1080, 'h': 2400}),
                            ('_inbox/loose/IMG-20250702-WA0003.jpg', '2025:07:02 18:00:00', {'model': ''}),
                            ('library/2025/06/IMG_2300.PNG', '2025:06:03 08:00:00', {'model': '', 'w': 1179, 'h': 2556}),
                            ('library/2025/06/meme.jpg', '2025:06:04 08:00:00', {'model': ''})):
        put(rel, blob(rel), when)
        looks[rel] = look
    (root / 'dates.json.meta').write_text(json.dumps(looks))
    dates_file.write_text(json.dumps(dates))
    # photos "deleted in Immich": files still in the library, one Live Photo, one already gone
    trashed = []
    for i, (rel, data) in enumerate([('library/2025/03/IMG_1001.JPG', b'march-a'), ('library/2025/03/IMG_1002.JPG', b'march-b'),
                                     ('library/2025/04/IMG_1100.HEIC', b'live-still'), ('library/2025/04/IMG_1100.MOV', b'live-clip'),
                                     ('library/2025/02/screenshot.png', b'shot')]):
        (media / rel).parent.mkdir(parents=True, exist_ok=True)
        (media / rel).write_bytes(data)
    (root / 'trashed.json').write_text(json.dumps([
        ('1', 'library/2025/03/IMG_1001.JPG', 'march-a', {}), ('2', 'library/2025/03/IMG_1002.JPG', 'march-b', {}),
        ('3', 'library/2025/04/IMG_1100.HEIC', 'live-still', {'livePhotoVideoId': '4'}),
        ('4', 'library/2025/04/IMG_1100.MOV', 'live-clip', {'type': 'VIDEO'}),
        ('5', 'library/2025/02/screenshot.png', 'shot', {}), ('6', 'library/2024/12/already_gone.jpg', 'x', {}),
        ('7', None, 'x', {'originalPath': '/data/upload/ab/cd/uploaded-in-immich.jpg', 'originalFileName': 'uploaded-in-immich.jpg'})]))

sys.path.insert(0, str(HERE))
from fake_immich import FakeImmich, sha1b64  # noqa: E402
assets = []
for id_, rel, content, extra in json.loads((root / 'trashed.json').read_text()):
    path = '/mnt/mahir-personal/' + rel if rel else extra['originalPath']
    assets.append({'id': id_, 'originalPath': path, 'originalFileName': os.path.basename(path), 'isTrashed': True,
                   'type': 'IMAGE', 'checksum': sha1b64(content), **extra})
library_assets, unscanned_assets = [], []
for path in sorted((media / 'library').rglob('*')):
    if path.is_file() and path.suffix.lower() in {'.jpg', '.jpeg', '.heic', '.mov', '.mp4', '.png'}:
        rel = path.relative_to(media).as_posix()
        asset = {'id': str(uuid.uuid5(uuid.NAMESPACE_URL, rel)),
                 'originalPath': '/mnt/mahir-personal/' + rel,
                 'originalFileName': path.name, 'isTrashed': False, 'type': 'IMAGE'}
        (unscanned_assets if rel.startswith('library/2025/06/Not_scanned_yet/') else library_assets).append(asset)
lake_id = str(uuid.uuid5(uuid.NAMESPACE_URL, 'library/2025/06/Lake_weekend/IMG_2100.JPG'))
immich = FakeImmich(assets + library_assets, key='demo-key', albums=[
    {'id': str(uuid.uuid4()), 'albumName': 'Lake weekend', 'assetIds': [lake_id]}],
    libraries=[{'id': str(uuid.uuid5(uuid.NAMESPACE_URL, 'personal-library')), 'name': 'Personal library',
                'importPaths': ['/mnt/mahir-personal/library']}], scan_assets=unscanned_assets)

shim = tools / 'exiftool'
shim.write_text((HERE / 'fake_exiftool.py').read_text())
shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
os.environ.update(PATH=f'{tools}:{os.environ["PATH"]}', FAKE_DATES=str(dates_file), ROOT=str(media),
                  MEDIA_ROOT=str(media), STATE_DIR=str(state), PORT=port, BIND='127.0.0.1', IMMICH_URL=immich.url, IMMICH_API_KEY='demo-key')
print(f'demo library in {root}')
print(f'http://127.0.0.1:{port}/')
from photo_jobs import core, server  # noqa: E402
if os.environ.get('DEMO_SLOW'):   # make a scan last long enough to watch: DEMO_SLOW=0.6 python3 dev/demo.py
    _digest, pause = core._digest, float(os.environ['DEMO_SLOW'])
    core._digest = lambda *a, **k: (__import__('time').sleep(pause), _digest(*a, **k))[1]
server.main()
