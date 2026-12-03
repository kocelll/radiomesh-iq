"""Test helper (not used by the program): write a small PMTiles v3 archive, optionally with leaf directories."""
import gzip
import struct

from pmtiles_reader import zxy_to_tileid


def varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def directory(entries):
    out = bytearray(varint(len(entries)))
    last = 0
    for tile_id, *_ in entries:
        out += varint(tile_id - last)
        last = tile_id
    for _, _, _, run in entries:
        out += varint(run)
    for _, _, length, _ in entries:
        out += varint(length)
    for index, (_, offset, length, _) in enumerate(entries):
        if index and offset == entries[index - 1][1] + entries[index - 1][2]:
            out += varint(0)
        else:
            out += varint(offset + 1)
    return gzip.compress(bytes(out))


def write(path, tiles, leaf_size=None):
    """tiles: {(z, x, y): bytes}. Identical contents are stored once (like real archives)."""
    by_id = sorted((zxy_to_tileid(*key), data) for key, data in tiles.items())
    data = bytearray()
    seen = {}
    entries = []
    for tile_id, content in by_id:
        if content in seen:
            offset = seen[content]
        else:
            offset = len(data)
            seen[content] = offset
            data += content
        if entries and entries[-1][1] == offset and entries[-1][0] + entries[-1][3] == tile_id:
            entries[-1] = (entries[-1][0], offset, len(content), entries[-1][3] + 1)
        else:
            entries.append((tile_id, offset, len(content), 1))
    leaves = bytearray()
    if leaf_size:
        root_entries = []
        for start in range(0, len(entries), leaf_size):
            chunk = entries[start:start + leaf_size]
            blob = directory(chunk)
            root_entries.append((chunk[0][0], len(leaves), len(blob), 0))
            leaves += blob
        root = directory(root_entries)
    else:
        root = directory(entries)
    metadata = gzip.compress(b'{"name":"test"}')
    root_offset = 127
    metadata_offset = root_offset + len(root)
    leaf_offset = metadata_offset + len(metadata)
    data_offset = leaf_offset + len(leaves)
    header = b'PMTiles' + bytes([3]) + struct.pack('<11Q', root_offset, len(root), metadata_offset, len(metadata),
                                                   leaf_offset, len(leaves), data_offset, len(data),
                                                   len(tiles), len(entries), len(seen))
    header += bytes([1, 2, 2, 1, 0, 15]) + struct.pack('<4i', -1800000000, -850000000, 1800000000, 850000000)
    header += bytes([0]) + struct.pack('<2i', 0, 0)
    assert len(header) == 127
    with open(path, 'wb') as handle:
        handle.write(header + root + metadata + leaves + data)
