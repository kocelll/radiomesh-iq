"""Draw Protomaps vector tiles (OpenStreetMap data) as map images in three looks: Ciemna, Szara, Kolorowa.

Own style, written for RadioMesh IQ: quiet base colours so coloured mesh routes stay readable.
Labels (places) are returned separately and drawn by the map on top, so they are never cut at tile edges.
"""
import math

from PIL import Image, ImageDraw

import vector_tiles

SIZE = 256
SUPER = 2          # draw at 512 px and scale down: smooth (anti-aliased) lines

LOOKS = {
    'Ciemna': dict(
        water='#0c1f33', land='#181d26', green='#1b2a23', forest='#1a2821', farm='#1b2027', urban='#20252f',
        residential='#22272f', industrial='#262630', special='#232634', sand='#24231f', building='#2b303b',
        river='#16334d', minor='#343c4a', minor_case=None, major='#4d5668', major_case='#262c36',
        highway='#7d6a43', highway_case='#3a3122', path='#2e3744', rail='#454b58', aeroway='#2c3340',
        country='#8b7cab', region='#4c5166', label='#c6cfdd', halo='#0b1018', city='#b9c3d2'),
    'Szara': dict(
        water='#c6d0d9', land='#ebecee', green='#dfe4de', forest='#d6ddd5', farm='#eceee8', urban='#e4e5e7',
        residential='#e2e3e5', industrial='#dcdcdf', special='#e0e0e4', sand='#e9e7e1', building='#d3d5d9',
        river='#b9c6d2', minor='#ffffff', minor_case='#c9ccd0', major='#ffffff', major_case='#aeb3b9',
        highway='#f7f7f7', highway_case='#8f959c', path='#c3c6cb', rail='#a2a6ab', aeroway='#d9dbde',
        country='#8a8796', region='#b1b0bb', label='#3c4249', halo='#f6f7f8', city='#22272d'),
    'Kolorowa': dict(
        water='#aad3df', land='#f2efe9', green='#c8facc', forest='#add19e', farm='#eef0d5', urban='#e8e3dc',
        residential='#e0dfdf', industrial='#ebdbe8', special='#e9e1ef', sand='#f5e9c6', building='#d9d0c9',
        river='#aad3df', minor='#ffffff', minor_case='#c3c3c3', major='#fcd6a4', major_case='#c49a62',
        highway='#e892a2', highway_case='#b5536a', path='#e0a090', rail='#7a7a7a', aeroway='#d6d2e3',
        country='#9e7cb5', region='#b8a7c6', label='#333333', halo='#ffffff', city='#111111'),
}

GREEN = {'park', 'grass', 'garden', 'golf_course', 'playground', 'pitch', 'recreation_ground', 'village_green',
         'allotments', 'cemetery', 'grave_yard', 'meadow', 'grassland', 'nature_reserve', 'national_park',
         'protected_area', 'zoo', 'dog_park', 'camp_site'}
FOREST = {'forest', 'wood', 'scrub', 'orchard', 'vineyard', 'wetland', 'marsh', 'swamp', 'heath'}
FARM = {'farmland', 'farmyard', 'greenhouse_horticulture', 'plant_nursery', 'crop', 'barren'}
URBAN = {'urban_area', 'residential'}
INDUSTRIAL = {'industrial', 'railway', 'brownfield', 'landfill', 'quarry', 'construction', 'military',
              'port', 'garages', 'works'}
SPECIAL = {'commercial', 'retail', 'school', 'university', 'college', 'hospital', 'kindergarten', 'airfield',
           'aerodrome', 'platform', 'pedestrian', 'parking', 'religious', 'stadium', 'sports_centre'}
SAND = {'beach', 'sand', 'bare_rock', 'scree', 'glacier', 'desert'}


def fill_of(kind, style):
    if kind in GREEN:
        return style['green']
    if kind in FOREST:
        return style['forest']
    if kind in FARM:
        return style['farm']
    if kind in URBAN:
        return style['residential']
    if kind in INDUSTRIAL:
        return style['industrial']
    if kind in SPECIAL:
        return style['special']
    if kind in SAND:
        return style['sand']
    return None


def road_width(kind, z):
    """Display width in px for a road kind at a zoom level (0 = not drawn)."""
    table = {
        'highway': ((6, .8), (8, 1.2), (10, 1.8), (12, 2.6), (13, 3.5), (14, 5.), (15, 7.), (16, 10.)),
        'major_road': ((8, .7), (10, 1.), (11, 1.4), (12, 2.), (13, 2.8), (14, 4.), (15, 6.), (16, 8.)),
        'minor_road': ((12, .6), (13, 1.1), (14, 2.2), (15, 3.6), (16, 5.)),
        'path': ((14, .6), (15, .9), (16, 1.2)),
        'other': ((14, .8), (15, 1.4)),
        'rail': ((9, .5), (12, .8), (14, 1.2)),
        'aeroway': ((11, 1.), (13, 3.), (15, 8.)),
        'ferry': ((9, .6),),
    }.get(kind)
    if not table:
        return 0
    width = 0
    for start, value in table:
        if z >= start:
            width = value
    return width


def ring_area(ring):
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:]))


def polygons(parts):
    """Group MVT rings into [exterior, holes...] using ring orientation."""
    groups = []
    sign = None
    for ring in parts:
        if len(ring) < 4:
            continue
        area = ring_area(ring)
        if not area:
            continue
        if sign is None:
            sign = area > 0
        if (area > 0) == sign or not groups:
            groups.append([ring])
        else:
            groups[-1].append(ring)
    return groups


class Painter:
    def __init__(self, z, x, y, source, look):
        self.z = z
        self.style = LOOKS.get(look, LOOKS['Ciemna'])
        sz, sx, sy = source
        self.factor = 2 ** (z - sz)                # overzoom: this tile is a part of the source tile
        self.dx = (x - sx * self.factor)
        self.dy = (y - sy * self.factor)
        self.px = SIZE * SUPER
        self.image = Image.new('RGB', (self.px, self.px), self.style['water'])
        self.draw = ImageDraw.Draw(self.image)
        self.extent = 4096

    def points(self, ring):
        k = self.px * self.factor / self.extent
        ox, oy = self.dx * self.px, self.dy * self.px
        return [(u * k - ox, v * k - oy) for u, v in ring]

    def visible(self, ring):
        k = self.factor / self.extent
        xs = [u for u, _ in ring]
        ys = [v for _, v in ring]
        return not (max(xs) * k < self.dx or min(xs) * k > self.dx + 1 or
                    max(ys) * k < self.dy or min(ys) * k > self.dy + 1)

    def polygon(self, parts, color):
        for group in polygons(parts):
            if not self.visible(group[0]):
                continue
            exterior = self.points(group[0])
            if len(group) == 1:
                self.draw.polygon(exterior, fill=color)
                continue
            # With holes: paint through a mask so lakes / clearings stay open.
            xs = [p[0] for p in exterior]
            ys = [p[1] for p in exterior]
            left, top = max(0, int(min(xs))), max(0, int(min(ys)))
            right, bottom = min(self.px, int(max(xs)) + 2), min(self.px, int(max(ys)) + 2)
            if right <= left or bottom <= top:
                continue
            mask = Image.new('L', (right - left, bottom - top), 0)
            pen = ImageDraw.Draw(mask)
            pen.polygon([(px - left, py - top) for px, py in exterior], fill=255)
            for hole in group[1:]:
                pen.polygon([(px - left, py - top) for px, py in self.points(hole)], fill=0)
            self.image.paste(color, (left, top, right, bottom), mask)

    def line(self, parts, color, width, dash=False):
        if width <= 0:
            return
        w = max(1, round(width * SUPER))
        for part in parts:
            if len(part) < 2 or not self.visible(part):
                continue
            points = self.points(part)
            if dash:
                self.dashed(points, color, w)
            else:
                self.draw.line(points, fill=color, width=w, joint='curve')

    def dashed(self, points, color, width, on=10, off=7):
        """Dashes continue across vertices (distance measured along the whole line)."""
        step = on + off
        walked = 0.
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            length = math.hypot(x1 - x0, y1 - y0)
            if not length:
                continue
            position = 0.
            while position < length:
                phase = (walked + position) % step
                if phase < on:
                    end = min(length, position + on - phase)
                    self.draw.line([(x0 + (x1 - x0) * position / length, y0 + (y1 - y0) * position / length),
                                    (x0 + (x1 - x0) * end / length, y0 + (y1 - y0) * end / length)],
                                   fill=color, width=width)
                    position = end
                else:
                    position += step - phase
            walked += length

    def finish(self):
        return self.image.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


PLACE_RANK = {'country': 100, 'region': 80, 'locality': 50, 'macrohood': 30, 'neighbourhood': 20}


def render(data, z, x, y, source, look):
    """(PIL image 256×256, labels). source = (z, x, y) of the vector tile used (an ancestor when overzoomed).
    Labels: [(lat, lon, name, rank, kind)] inside this tile."""
    painter = Painter(z, x, y, source, look)
    s = painter.style
    wanted = {'earth', 'landcover', 'landuse', 'water', 'roads', 'boundaries', 'places'}
    if z >= 14:
        wanted.add('buildings')
    layers = vector_tiles.decode(data, wanted) if data else {}
    for name in ('earth', 'landcover', 'landuse', 'water', 'buildings', 'roads', 'boundaries', 'places'):
        layer = layers.get(name)
        if layer is not None:
            painter.extent = layer.extent
    labels = []
    earth = layers.get('earth')
    if earth:
        painter.extent = earth.extent
        for kind, props, parts in earth.features():
            if kind == 3:
                painter.polygon(parts, s['land'])
    for name in ('landcover', 'landuse'):
        layer = layers.get(name)
        if not layer:
            continue
        painter.extent = layer.extent
        for kind, props, parts in sorted(layer.features(), key=lambda f: f[1].get('sort_rank', 0)):
            color = fill_of(props.get('kind'), s)
            if kind == 3 and color:
                painter.polygon(parts, color)
    water = layers.get('water')
    if water:
        painter.extent = water.extent
        for kind, props, parts in water.features():
            if kind == 3:
                painter.polygon(parts, s['water'])
            elif kind == 2:
                width = {'river': 2.2, 'canal': 1.6, 'stream': .8, 'ditch': .5, 'drain': .5}.get(props.get('kind'), .8)
                width *= 1 if z >= 13 else .6 if z >= 10 else .4
                painter.line(parts, s['river'], width)
    buildings = layers.get('buildings')
    if buildings:
        painter.extent = buildings.extent
        for kind, props, parts in buildings.features():
            if kind == 3:
                painter.polygon(parts, s['building'])
    roads = layers.get('roads')
    if roads:
        painter.extent = roads.extent
        features = [f for f in roads.features() if f[0] == 2]
        features.sort(key=lambda f: f[1].get('sort_rank', 0))
        order = ('path', 'other', 'aeroway', 'minor_road', 'major_road', 'highway')
        for casing in (True, False):
            for wanted_kind in order:
                for kind, props, parts in features:
                    road = props.get('kind')
                    if road != wanted_kind or props.get('min_zoom', 0) > z + .5:
                        continue
                    width = road_width(road, z)
                    if road == 'aeroway':
                        if not casing:
                            painter.line(parts, s['aeroway'], width)
                        continue
                    if road in ('path', 'other'):
                        if not casing:
                            painter.line(parts, s['path'], width, dash=road == 'path' and z >= 15)
                        continue
                    case = s.get(road.replace('_road', '') + '_case') if road != 'minor_road' else s['minor_case']
                    if road == 'major_road':
                        case = s['major_case']
                    if casing:
                        if case and width >= 1.5:
                            painter.line(parts, case, width + 1.4)
                    else:
                        painter.line(parts, s['highway' if road == 'highway' else 'major' if road == 'major_road' else 'minor'], width)
        for kind, props, parts in features:
            if props.get('kind') == 'rail':
                painter.line(parts, s['rail'], road_width('rail', z), dash=z >= 13)
            elif props.get('kind') == 'ferry':
                painter.line(parts, s['river'], road_width('ferry', z), dash=True)
    boundaries = layers.get('boundaries')
    if boundaries:
        painter.extent = boundaries.extent
        for kind, props, parts in boundaries.features():
            level = props.get('kind')
            if level == 'country':
                painter.line(parts, s['country'], 1.6 if z >= 6 else 1.1, dash=True)
            elif level == 'region' and z >= 6:
                painter.line(parts, s['region'], .8, dash=True)
    places = layers.get('places')
    if places:
        k = painter.factor / places.extent
        n = 2 ** z
        for kind, props, parts in places.features():
            if kind != 1 or not parts:
                continue
            name = props.get('name:pl') or props.get('name')
            place = props.get('kind')
            if not name or props.get('min_zoom', 0) > z + .5 or place not in PLACE_RANK:
                continue
            for u, v in (point for part in parts for point in part):
                tx, ty = u * k - painter.dx, v * k - painter.dy
                if not (0 <= tx < 1 and 0 <= ty < 1):
                    continue
                lon = (x + tx) / n * 360 - 180
                lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + ty) / n))))
                rank = PLACE_RANK[place] + (props.get('population_rank') or 0)
                labels.append((lat, lon, name, rank, place))
    return painter.finish(), labels
