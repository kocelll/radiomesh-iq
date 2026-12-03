"""Mapbox Vector Tile decoding (written from the public MVT 2.1 specification) – pure Python, no protobuf library."""
import gzip
import struct


def varint(data, pos):
    shift = value = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7


def fields(data):
    """Yield (field number, wire type, value) of one protobuf message; length-delimited values are memoryviews."""
    pos, end = 0, len(data)
    while pos < end:
        key, pos = varint(data, pos)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = varint(data, pos)
        elif wire == 2:
            length, pos = varint(data, pos)
            value = data[pos:pos + length]
            pos += length
        elif wire == 1:
            value = data[pos:pos + 8]
            pos += 8
        elif wire == 5:
            value = data[pos:pos + 4]
            pos += 4
        else:
            raise ValueError('MVT: nieobsługiwany typ pola')
        yield number, wire, value


def packed(data):
    out = []
    pos, end = 0, len(data)
    while pos < end:
        value, pos = varint(data, pos)
        out.append(value)
    return out


def zigzag(n):
    return (n >> 1) ^ -(n & 1)


def value_of(data):
    for number, wire, value in fields(data):
        if number == 1:
            return bytes(value).decode('utf-8', 'replace')
        if number == 2:
            return struct.unpack('<f', value)[0]
        if number == 3:
            return struct.unpack('<d', value)[0]
        if number in (4, 5):
            return value if number == 5 or value < 1 << 63 else value - (1 << 64)
        if number == 6:
            return zigzag(value)
        if number == 7:
            return bool(value)
    return None


def geometry(commands):
    """Decode a command stream into a list of parts (lists of (x, y) in tile units)."""
    parts, current = [], None
    x = y = 0
    pos, end = 0, len(commands)
    while pos < end:
        command = commands[pos]
        pos += 1
        op, count = command & 7, command >> 3
        if op == 1 or op == 2:
            for _ in range(count):
                x += zigzag(commands[pos])
                y += zigzag(commands[pos + 1])
                pos += 2
                if op == 1:
                    current = [(x, y)]
                    parts.append(current)
                elif current is not None:
                    current.append((x, y))
        elif op == 7:
            if current:
                current.append(current[0])
    return parts


class Layer:
    __slots__ = ('name', 'extent', 'keys', 'values', 'raw_features')

    def __init__(self, data):
        self.name, self.extent = '', 4096
        self.keys, self.values, self.raw_features = [], [], []
        for number, wire, value in fields(data):
            if number == 1:
                self.name = bytes(value).decode('utf-8', 'replace')
            elif number == 2:
                self.raw_features.append(value)
            elif number == 3:
                self.keys.append(bytes(value).decode('utf-8', 'replace'))
            elif number == 4:
                self.values.append(value_of(value))
            elif number == 5:
                self.extent = value

    def features(self):
        """Yield (type, properties, parts). Type: 1 point, 2 line, 3 polygon."""
        keys, values = self.keys, self.values
        for raw in self.raw_features:
            kind, tags, commands = 0, (), ()
            for number, wire, value in fields(raw):
                if number == 2:
                    tags = packed(value)
                elif number == 3:
                    kind = value
                elif number == 4:
                    commands = packed(value)
            properties = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags) - 1, 2)}
            yield kind, properties, geometry(commands)


def decode(data, wanted=None):
    """{layer name: Layer}; gzip input is unpacked. `wanted` limits which layers are parsed."""
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    view = memoryview(data)
    layers = {}
    for number, wire, value in fields(view):
        if number != 3:
            continue
        if wanted is not None:
            # Peek at the name (field 1 comes first in practice) before parsing the whole layer.
            name = None
            for n, w, v in fields(value):
                if n == 1:
                    name = bytes(v).decode('utf-8', 'replace')
                    break
            if name not in wanted:
                continue
        layer = Layer(value)
        layers[layer.name] = layer
    return layers
