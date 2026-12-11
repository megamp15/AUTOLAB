"""The name of the nearest town to a GPS position, with no network: a list of the world's towns
is shipped with the app.

places.tsv.gz is GeoNames' cities1000 (every place with 1,000 people or more: latitude, longitude,
name, state or region, country code), countries.tsv the country names. GeoNames data is licensed
CC BY 4.0 (https://www.geonames.org). A park or a trail has no town, so its photos get the name of
the nearest one: Big Bend comes out as Presidio. The name is a suggestion to correct, not a fact.
"""
import collections
import gzip
import math
import os
import re
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
CELL = 0.5          # degrees: the grid the towns are indexed by
_grid = _countries = None


def _load():
    global _grid, _countries
    if _grid is None:
        grid = collections.defaultdict(list)
        with gzip.open(os.path.join(HERE, 'places.tsv.gz'), 'rt', encoding='utf-8') as f:
            for line in f:
                lat, lon, name, admin, cc = line.rstrip('\n').split('\t')
                lat, lon = float(lat), float(lon)
                grid[(math.floor(lat / CELL), math.floor(lon / CELL))].append((lat, lon, name, admin, cc))
        with open(os.path.join(HERE, 'countries.tsv'), encoding='utf-8') as f:
            _countries = dict(line.rstrip('\n').split('\t') for line in f if line.strip())
        _grid = grid
    return _grid


def km(a, b):
    """Kilometres between two (latitude, longitude) points."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1, h)))


_seen = {}


def nearest(lat, lon):
    """{'name', 'admin', 'cc', 'country'} of the town nearest a position, or None when there is none
    within about 150 km (the open sea). Remembered per hundredth of a degree: a trip's photos
    are taken in the same few places."""
    key = (round(lat, 2), round(lon, 2))
    if key not in _seen:
        grid, best, here = _load(), None, (math.floor(lat / CELL), math.floor(lon / CELL))
        for reach in (1, 3):                      # the cells around it, then further out for empty country
            for dy in range(-reach, reach + 1):
                for dx in range(-reach, reach + 1):
                    for row in grid.get((here[0] + dy, here[1] + dx), ()):
                        d = (row[0] - lat) ** 2 + ((row[1] - lon) * math.cos(math.radians(lat))) ** 2
                        if best is None or d < best[0]:
                            best = (d, row)
            if best:
                break
        _seen[key] = (None if not best or km((lat, lon), best[1][:2]) > 150 else
                      {'name': best[1][2], 'admin': best[1][3], 'cc': best[1][4], 'country': _countries.get(best[1][4], best[1][4])})
    return _seen[key]


def folder_word(text):
    """A place name as part of a folder name: 'São Paulo' -> 'Sao_Paulo'."""
    plain = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    return re.sub(r'[^A-Za-z0-9]+', '_', plain).strip('_')
