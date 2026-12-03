"""Read PMTiles v3 archives (local file or HTTP Range), written from the public PMTiles v3 specification.

Used to cut a region out of the Protomaps basemap (OpenStreetMap data, ODbL) for the offline map.
"""
import gzip
import struct
import zlib

HEADER_SIZE = 127
NONE, GZIP = 1, 2


def zxy_to_tileid(z, x, y):
    """Tile id of the Hilbert-ordered pyramid (spec: all tiles of lower zooms come first)."""
    if z > 31 or x >= 1 << z or y >= 1 << z or x < 0 or y < 0:
        raise ValueError('tile outside the zoom level')
    acc = ((1 << (2 * z)) - 1) // 3
    n = 1 << z
    d = 0
    s = n >> 1
    while s > 0:
        rx = 1 if x & s else 0
        ry = 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x, y = n - 1 - x, n - 1 - y
            x, y = y, x
        s >>= 1
    return acc + d


def tileid_to_zxy(tile_id):
    acc = 0
    for z in range(32):
        count = 1 << (2 * z)
        if acc + count > tile_id:
            d = tile_id - acc
            n = 1 << z
            x = y = 0
            s = 1
            while s < n:
                rx = 1 & (d // 2)
                ry = 1 & (d ^ rx)
                if ry == 0:
                    if rx == 1:
                        x, y = s - 1 - x, s - 1 - y
                    x, y = y, x
                x += s * rx
                y += s * ry
                d //= 4
                s *= 2
            return z, x, y
        acc += count
    raise ValueError('tile id too large')


def decompress(data, kind):
    if kind in (NONE, 0):
        return data
    if kind == GZIP:
        return gzip.decompress(data) if data[:2] == b'\x1f\x8b' else zlib.decompress(data)
    raise ValueError(f'PMTiles: nieobsługiwana kompresja {kind}')


def read_varint(data, pos):
    shift = value = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7


def parse_header(data):
    if len(data) < HEADER_SIZE or data[:7] != b'PMTiles':
        raise ValueError('To nie jest plik PMTiles.')
    if data[7] != 3:
        raise ValueError(f'PMTiles w wersji {data[7]} – obsługiwana jest wersja 3.')
    names = ('root_offset', 'root_length', 'metadata_offset', 'metadata_length', 'leaf_offset', 'leaf_length',
             'data_offset', 'data_length', 'addressed_tiles', 'tile_entries', 'tile_contents')
    header = dict(zip(names, struct.unpack_from('<11Q', data, 8)))
    header.update(clustered=bool(data[96]), internal_compression=data[97], tile_compression=data[98],
                  tile_type=data[99], min_zoom=data[100], max_zoom=data[101])
    header['bounds'] = tuple(v / 1e7 for v in struct.unpack_from('<4i', data, 102))   # min lon, min lat, max lon, max lat
    return header


def parse_directory(data):
    """[(tile_id, offset, length, run_length)]; run_length 0 = leaf directory."""
    count, pos = read_varint(data, 0)
    ids, runs, lengths, offsets = [], [], [], []
    last = 0
    for _ in range(count):
        delta, pos = read_varint(data, pos)
        last += delta
        ids.append(last)
    for target in (runs, lengths):
        for _ in range(count):
            value, pos = read_varint(data, pos)
            target.append(value)
    for index in range(count):
        value, pos = read_varint(data, pos)
        if value == 0 and index > 0:
            offsets.append(offsets[-1] + lengths[index - 1])
        else:
            offsets.append(value - 1)
    return list(zip(ids, offsets, lengths, runs))


def find(entries, tile_id):
    """Entry covering tile_id (binary search), or None."""
    low, high = 0, len(entries) - 1
    while low <= high:
        middle = (low + high) // 2
        if entries[middle][0] < tile_id:
            low = middle + 1
        elif entries[middle][0] > tile_id:
            high = middle - 1
        else:
            return entries[middle]
    if high >= 0:
        entry = entries[high]
        if entry[3] == 0 or tile_id - entry[0] < entry[3]:
            return entry
    return None


def file_fetch(path):
    def fetch(offset, length):
        with open(path, 'rb') as handle:
            handle.seek(offset)
            return handle.read(length)
    return fetch


def http_fetch(url, timeout=30):
    from urllib.request import Request
    from network_http import urlopen

    def fetch(offset, length):
        request = Request(url, headers={'Range': f'bytes={offset}-{offset + length - 1}',
                                        'User-Agent': 'RadioMesh-IQ (+https://radiomesh.pl)'})
        with urlopen(request, timeout=timeout) as response:
            if getattr(response, 'status', 206) == 200 and offset:
                raise IOError('Serwer nie obsługuje pobierania fragmentów (HTTP Range).')
            data = response.read(length + 1)
        if len(data) != length:
            raise IOError(f'Niepełna odpowiedź serwera ({len(data)} z {length} B).')
        return data
    return fetch


class Reader:
    def __init__(self, fetch):
        self.fetch = fetch
        self.header = parse_header(fetch(0, HEADER_SIZE))
        h = self.header
        self.root = parse_directory(decompress(fetch(h['root_offset'], h['root_length']), h['internal_compression']))
        self.leaves = {}

    def leaf(self, offset, length):
        key = (offset, length)
        if key not in self.leaves:
            h = self.header
            raw = self.fetch(h['leaf_offset'] + offset, length)
            self.leaves[key] = parse_directory(decompress(raw, h['internal_compression']))
        return self.leaves[key]

    def prefetch_leaves(self, entries, gap=64 * 1024, limit=4 * 1024 * 1024):
        """Fetch many leaf directories with a few merged range requests."""
        h = self.header
        todo = sorted({(o, n) for o, n in entries if (o, n) not in self.leaves})
        groups = []
        for offset, length in todo:
            if groups and offset - groups[-1][1] <= gap and offset + length - groups[-1][0] <= limit:
                groups[-1][1] = max(groups[-1][1], offset + length)
                groups[-1][2].append((offset, length))
            else:
                groups.append([offset, offset + length, [(offset, length)]])
        for start, end, items in groups:
            data = self.fetch(h['leaf_offset'] + start, end - start)
            for offset, length in items:
                raw = data[offset - start:offset - start + length]
                self.leaves[(offset, length)] = parse_directory(decompress(raw, h['internal_compression']))
        self.requests = getattr(self, 'requests', 0) + len(groups)

    def locate(self, tile_id):
        """(absolute offset, length) of a tile's data or None."""
        entries = self.root
        for _ in range(4):
            entry = find(entries, tile_id)
            if entry is None:
                return None
            if entry[3]:
                return self.header['data_offset'] + entry[1], entry[2]
            entries = self.leaf(entry[1], entry[2])
        return None

    def tile(self, z, x, y):
        where = self.locate(zxy_to_tileid(z, x, y))
        return self.fetch(*where) if where else None

    def metadata(self):
        import json
        h = self.header
        if not h['metadata_length']:
            return {}
        raw = decompress(self.fetch(h['metadata_offset'], h['metadata_length']), h['internal_compression'])
        try:
            return json.loads(raw)
        except ValueError:
            return {}
