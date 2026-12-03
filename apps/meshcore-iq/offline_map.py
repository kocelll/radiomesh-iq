"""Downloadable offline map (UX53-r30): a region cut out of the Protomaps basemap.

Data: Protomaps basemap, a Produced Work of OpenStreetMap (ODbL) – attribution "© OpenStreetMap".
tile.openstreetmap.org forbids downloading for offline use, so the offline map never uses it.
Storage: one SQLite file in the user data folder (tiles -> blobs, gzip MVT as in the archive).
"""
import datetime
import json
import math
import sqlite3
import threading
import time

import numpy as np

import pmtiles_reader as pm

BUILD_URL = 'https://build.protomaps.com/{date}.pmtiles'
ATTRIBUTION = '© OpenStreetMap · Protomaps'
EUROPE = ('Europa – ogólnie', (-25.0, 34.0, 45.0, 71.5), 6)        # always added, small: whole-continent overview
POLAND = ('Polska', (14.07, 48.99, 24.15, 54.91))
DETAIL = {10: 'Miasta i drogi krajowe', 11: 'Miasta i drogi', 12: 'Drogi i wsie', 13: 'Ulice (główne)',
          14: 'Wszystkie ulice', 15: 'Ulice i budynki'}


def store_path():
    """User data folder; tests (RADIOMESH_SETTINGS_PATH set) get a file next to their temporary settings."""
    import os
    from pathlib import Path
    if os.environ.get('RADIOMESH_OFFLINE_MAP'):
        return Path(os.environ['RADIOMESH_OFFLINE_MAP'])
    if os.environ.get('RADIOMESH_SETTINGS_PATH'):
        return Path(os.environ['RADIOMESH_SETTINGS_PATH']).parent / 'offline-map.sqlite'
    from platform_paths import user_data
    return user_data() / 'offline-map.sqlite'


def render_cache():
    return store_path().parent / 'offline-map-render'


def available(store=None):
    """True when a downloaded map with tiles exists."""
    store = store or Store()
    if not store.exists():
        return False
    try:
        return bool(store.areas())
    except sqlite3.Error:
        return False


def lonlat_tile(lon, lat, z):
    n = 1 << z
    lat = max(-85.0511, min(85.0511, lat))
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return min(n - 1, max(0, x)), min(n - 1, max(0, y))


def hilbert_ids(z, xs, ys):
    """Vectorised zxy_to_tileid for one zoom (numpy int64 arrays)."""
    x = xs.astype(np.int64).copy()
    y = ys.astype(np.int64).copy()
    n = 1 << z
    d = np.zeros_like(x)
    s = n >> 1
    while s > 0:
        rx = ((x & s) > 0).astype(np.int64)
        ry = ((y & s) > 0).astype(np.int64)
        d += s * s * ((3 * rx) ^ ry)
        flip = (ry == 0) & (rx == 1)
        x = np.where(flip, n - 1 - x, x)
        y = np.where(flip, n - 1 - y, y)
        swap = ry == 0
        x, y = np.where(swap, y, x), np.where(swap, x, y)
        s >>= 1
    return d + ((1 << (2 * z)) - 1) // 3


def wanted_ids(areas):
    """Sorted unique tile ids for [(bbox, min_zoom, max_zoom)]."""
    parts = []
    for (west, south, east, north), low, high in areas:
        for z in range(low, high + 1):
            x0, y0 = lonlat_tile(west, north, z)
            x1, y1 = lonlat_tile(east, south, z)
            xs, ys = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
            parts.append(hilbert_ids(z, xs.ravel(), ys.ravel()))
    return np.unique(np.concatenate(parts)) if parts else np.zeros(0, dtype=np.int64)


def tile_count(areas):
    return len(wanted_ids(areas))


class Plan:
    """What a download needs: tile id -> archive (offset, length), plus totals."""

    def __init__(self, reader, areas, progress=None, cancel=None):
        self.reader = reader
        self.areas = areas
        self.ids = wanted_ids(areas)
        self.tiles = {}            # tile id -> (offset, length)
        self.directory_bytes = 0
        self.progress = progress
        self.cancel = cancel
        self.walk(reader.root, 0, None)
        contents = {}
        for offset, length in self.tiles.values():
            contents[offset] = length
        self.contents = sorted(contents.items())
        self.bytes = sum(length for _, length in self.contents)

    def walk(self, entries, depth, limit):
        ids = self.ids
        h = self.reader.header
        leaves = []
        for index, (tile_id, offset, length, run) in enumerate(entries):
            if self.cancel is not None and self.cancel.is_set():
                raise InterruptedError
            end = entries[index + 1][0] if index + 1 < len(entries) else (limit if limit is not None else 1 << 62)
            if run:
                end = tile_id + run
            low, high = np.searchsorted(ids, [tile_id, end])
            if high <= low:
                continue
            if run:
                where = (h['data_offset'] + offset, length)
                for wanted in ids[low:high]:
                    self.tiles[int(wanted)] = where
            elif depth < 3:
                leaves.append((offset, length, end))
        if leaves:
            self.reader.prefetch_leaves([(o, n) for o, n, _ in leaves])
            for offset, length, end in leaves:
                self.directory_bytes += length
                if self.progress:
                    self.progress('plan', self.directory_bytes, None)
                self.walk(self.reader.leaf(offset, length), depth + 1, end)


class Store:
    """SQLite file with the downloaded map: tiles (z, x, y) -> blob (gzip MVT)."""

    def __init__(self, path=None):
        self.path = path or store_path()
        self.lock = threading.Lock()
        self.connection = None

    def db(self):
        if self.connection is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(self.path), check_same_thread=False, timeout=15)
            connection.executescript('''
                create table if not exists meta(key text primary key, value text);
                create table if not exists blobs(id integer primary key, data blob not null);
                create table if not exists tiles(z integer, x integer, y integer, blob integer,
                                                 primary key(z, x, y)) without rowid;''')
            self.connection = connection
        return self.connection

    def exists(self):
        return self.path.exists() and self.path.stat().st_size > 0

    def get(self, z, x, y):
        with self.lock:
            row = self.db().execute('select data from blobs join tiles on blobs.id = tiles.blob '
                                    'where z=? and x=? and y=?', (z, x, y)).fetchone()
        return row[0] if row else None

    def has(self, z, x, y):
        with self.lock:
            return self.db().execute('select 1 from tiles where z=? and x=? and y=?', (z, x, y)).fetchone() is not None

    def meta(self, key, default=None):
        with self.lock:
            row = self.db().execute('select value from meta where key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key, value):
        with self.lock:
            self.db().execute('insert or replace into meta values (?, ?)', (key, json.dumps(value, ensure_ascii=False)))
            self.db().commit()

    def areas(self):
        return self.meta('areas', [])

    def max_zoom(self):
        with self.lock:
            row = self.db().execute('select max(z) from tiles').fetchone()
        return row[0] if row and row[0] is not None else None

    def stored_blobs(self):
        with self.lock:
            return {row[0] for row in self.db().execute('select id from blobs')}

    def write(self, blobs, tiles):
        with self.lock:
            db = self.db()
            db.executemany('insert or replace into blobs values (?, ?)', blobs)
            db.executemany('insert or replace into tiles values (?, ?, ?, ?)', tiles)
            db.commit()

    def size(self):
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def remove_area(self, name):
        """Forget an area and the tiles only it needed (the overview stays)."""
        areas = [a for a in self.areas() if a['name'] != name]
        keep = wanted_ids([(tuple(a['bbox']), a['min_zoom'], a['max_zoom']) for a in areas])
        with self.lock:
            db = self.db()
            rows = db.execute('select z, x, y from tiles').fetchall()
            drop = []
            if rows:
                zs = np.array([r[0] for r in rows])
                xs = np.array([r[1] for r in rows])
                ys = np.array([r[2] for r in rows])
                ids = np.zeros(len(rows), dtype=np.int64)
                for z in np.unique(zs):
                    mask = zs == z
                    ids[mask] = hilbert_ids(int(z), xs[mask], ys[mask])
                gone = ~np.isin(ids, keep)
                drop = [rows[i] for i in np.nonzero(gone)[0]]
            db.executemany('delete from tiles where z=? and x=? and y=?', drop)
            db.execute('delete from blobs where id not in (select distinct blob from tiles)')
            db.execute('insert or replace into meta values (?, ?)', ('areas', json.dumps(areas, ensure_ascii=False)))
            generation = db.execute("select value from meta where key='generation'").fetchone()
            db.execute('insert or replace into meta values (?, ?)',
                       ('generation', json.dumps((json.loads(generation[0]) if generation else 0) + 1)))
            db.commit()
            db.execute('vacuum')
        return len(drop)

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None


def latest_build(fetch_factory=pm.http_fetch, today=None, days=10):
    """URL and header of the newest daily build that answers (they are kept for about a week)."""
    today = today or datetime.date.today()
    last_error = None
    for back in range(days):
        url = BUILD_URL.format(date=(today - datetime.timedelta(days=back)).strftime('%Y%m%d'))
        try:
            header = pm.parse_header(fetch_factory(url)(0, pm.HEADER_SIZE))
            return url, header
        except Exception as error:      # missing day (404) or network: try the day before
            last_error = error
    raise IOError(f'Nie znaleziono aktualnej mapy Protomaps ({last_error}).')


def chunks(contents, gap=256 * 1024, limit=8 * 1024 * 1024):
    """Merge nearby tile contents into few large range requests: [(start, end, [(offset, length)])]."""
    out = []
    for offset, length in contents:
        if out and offset - out[-1][1] <= gap and offset + length - out[-1][0] <= limit:
            start, end, items = out[-1]
            out[-1] = (start, max(end, offset + length), items + [(offset, length)])
        else:
            out.append((offset, offset + length, [(offset, length)]))
    return out


class Download(threading.Thread):
    """Plan, then fetch and store. report(kind, done, total) runs in this thread; kinds: plan, size, data, done, error."""

    def __init__(self, url, areas, store, report, estimate_only=False, fetch_factory=pm.http_fetch, names=None,
                 reader=None):
        super().__init__(daemon=True)
        self.reader = reader
        self.url, self.areas, self.store, self.report = url, areas, store, report
        self.estimate_only = estimate_only
        self.fetch_factory = fetch_factory
        self.names = names or []
        self.cancel = threading.Event()
        self.plan = None

    def run(self):
        try:
            reader = self.reader or pm.Reader(self.fetch_factory(self.url))
            fetch = reader.fetch
            self.plan = plan = Plan(reader, self.areas, self.report, self.cancel)
            self.report('size', plan.bytes, len(plan.tiles))
            if self.estimate_only:
                return
            if self.store.meta('build') not in (None, self.url):
                # Another daily build: offsets differ, so blobs cannot be reused for resuming.
                self.store.close()
                try:
                    self.store.path.unlink()
                except OSError:
                    pass
            self.store.set_meta('build', self.url)
            have = self.store.stored_blobs()
            by_offset = {}
            for tile_id, (offset, _) in plan.tiles.items():
                by_offset.setdefault(offset, []).append(tile_id)
            todo = [(o, n) for o, n in plan.contents if o not in have]
            done = plan.bytes - sum(n for _, n in todo)
            # Tiles whose blob is already stored still need their (z, x, y) rows.
            self.store.write([], [(*pm.tileid_to_zxy(t), o) for o, n in plan.contents if o in have for t in by_offset[o]])
            self.report('data', done, plan.bytes)
            for start, end, items in chunks(todo):
                if self.cancel.is_set():
                    raise InterruptedError
                data = fetch(start, end - start)
                blobs, tiles = [], []
                for offset, length in items:
                    blobs.append((offset, data[offset - start:offset - start + length]))
                    for tile_id in by_offset[offset]:
                        tiles.append((*pm.tileid_to_zxy(tile_id), offset))
                self.store.write(blobs, tiles)
                done += sum(length for _, length in items)
                self.report('data', done, plan.bytes)
            areas = [a for a in self.store.areas() if a['name'] not in self.names]
            for name, ((west, south, east, north), low, high) in zip(self.names, self.areas):
                areas.append(dict(name=name, bbox=[west, south, east, north], min_zoom=low, max_zoom=high,
                                  date=time.strftime('%Y-%m-%d')))
            self.store.set_meta('areas', areas)
            self.store.set_meta('attribution', ATTRIBUTION)
            self.store.set_meta('generation', (self.store.meta('generation', 0) or 0) + 1)
            self.report('done', plan.bytes, plan.bytes)
        except InterruptedError:
            self.report('cancelled', 0, 0)
        except Exception as error:
            self.report('error', str(error), None)


def human(size):
    for unit in ('B', 'kB', 'MB', 'GB'):
        if size < 1024 or unit == 'GB':
            return f'{size:.0f} {unit}' if unit in ('B', 'kB') else f'{size:.1f} {unit}'.replace('.', ',')
        size /= 1024
