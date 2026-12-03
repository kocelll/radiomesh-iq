"""Optional picture behind the spectrum trace: our offline map of Europe or the user's own image.

The picture is dimmed toward the plot colour so the trace stays readable. Settings live in
preferences.json ('spectrum_background': '' | 'map' | file path, 'spectrum_background_dim': 0..90).
"""
import json
from pathlib import Path

CHOICES = ('Brak', 'Mapa Europy (offline)', 'Własny obrazek…')
_cache = {}


def _prefs():
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(**values):
    import preferences
    target = preferences.path()
    try:
        data = _prefs()
        data.update(values)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.background.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


_settings = {}   # read once; the spectrum redraws many times a second


def _load():
    if not _settings:
        data = _prefs()
        value = data.get('spectrum_background', '')
        level = data.get('spectrum_background_dim', 55)
        _settings['source'] = value if isinstance(value, str) else ''
        _settings['dim'] = int(level) if isinstance(level, (int, float)) and 0 <= level <= 90 else 55
    return _settings


def reload():
    _settings.clear()
    _cache.clear()


def source():
    return _load()['source']


def dim():
    return _load()['dim']


def set_source(value):
    _save(spectrum_background=value or '')
    _load()['source'] = value or ''
    _cache.clear()


def set_dim(value):
    value = int(max(0, min(90, value)))
    _save(spectrum_background_dim=value)
    _load()['dim'] = value
    _cache.clear()


def choice_label(value=None):
    value = source() if value is None else value
    if not value:
        return CHOICES[0]
    if value == 'map':
        return CHOICES[1]
    return Path(value).name


def map_image(width, height):
    """Night-blue map of Europe drawn from the bundled land outlines (Natural Earth, public domain)."""
    from PIL import Image, ImageDraw
    image = Image.new('RGB', (width, height), '#0a1630')
    draw = ImageDraw.Draw(image)
    west, east, south, north = -25., 45., 34., 71.
    # Keep the map's shape: cover the plot, cropping the longer side.
    span_x = (east - west)
    span_y = (north - south) * 1.6
    scale = max(width / span_x, height / span_y)
    ox = (width - span_x * scale) / 2
    oy = (height - span_y * scale) / 2

    def xy(lon, lat):
        return ox + (lon - west) * scale, oy + (north - lat) * 1.6 * scale

    for lat in range(35, 71, 5):
        draw.line([xy(west, lat), xy(east, lat)], fill='#132449')
    for lon in range(-25, 46, 10):
        draw.line([xy(lon, south), xy(lon, north)], fill='#132449')
    try:
        land = json.loads((Path(__file__).parent / 'map-land.geojson').read_text(encoding='utf-8'))['features']
    except (OSError, ValueError, KeyError):
        land = []
    for feature in land:
        geometry = feature.get('geometry') or {}
        polygons = geometry.get('coordinates', []) if geometry.get('type') == 'MultiPolygon' else [geometry.get('coordinates', [])]
        for polygon in polygons:
            if polygon and len(polygon[0]) > 2:
                draw.polygon([xy(lon, lat) for lon, lat in polygon[0]], fill='#1b3566', outline='#3a68b0')
    return image


def picture(width, height, plot_color):
    """PIL image of the requested size, or None when no background is set or it cannot be read."""
    value = source()
    if not value or width < 2 or height < 2:
        return None
    key = (value, width, height, plot_color, dim())
    if key in _cache:
        return _cache[key]
    from PIL import Image, ImageOps
    try:
        if value == 'map':
            image = map_image(width, height)
        else:
            with Image.open(value) as opened:
                image = ImageOps.fit(opened.convert('RGB'), (width, height), Image.Resampling.LANCZOS)
    except (OSError, ValueError):
        return None
    image = Image.blend(image, Image.new('RGB', (width, height), plot_color), dim() / 100)
    _cache.clear()
    _cache[key] = image
    return image


def draw(canvas, left, top, right, bottom, plot_color):
    """Put the background under everything else on the plot; True when one was drawn."""
    from PIL import ImageTk
    width, height = int(right - left), int(bottom - top)
    image = picture(width, height, plot_color)
    if image is None:
        return False
    key = (id(image), width, height)
    if getattr(canvas, '_background_key', None) != key:
        canvas._background_photo = ImageTk.PhotoImage(image, master=canvas)
        canvas._background_key = key
    canvas.create_image(left, top, image=canvas._background_photo, anchor='nw', tags='spectrum-background')
    return True
