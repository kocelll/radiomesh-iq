"""Latest radiosonde positions from SondeHub or local Horus payload summaries."""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import time
from urllib.parse import urlencode
from urllib.request import Request
from network_http import urlopen


@dataclass(frozen=True)
class Position:
    serial: str
    model: str
    lat: float
    lon: float
    altitude: float | None
    frequency: int | None
    timestamp: float
    source: str


def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError):
        return None


def coordinates(lat, lon):
    lat, lon = number(lat), number(lon)
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError('Podaj szerokość od −90 do 90 i długość od −180 do 180.')
    return lat, lon


def position(row, serial, local=False):
    try:
        lat, lon = coordinates(row.get('latitude' if local else 'lat'), row.get('longitude' if local else 'lon'))
    except ValueError:
        return None
    if not isinstance(serial, str) or not serial.strip() or (lat, lon) == (0., 0.):
        return None
    if local:
        freq = number(row.get('f_centre'))
        if freq is None:
            value = number(str(row.get('freq', '')).split(' MHz')[0])
            freq = value * 1e6 if value is not None else None
        timestamp = time.time()
    else:
        value = number(row.get('tx_frequency', row.get('frequency')))
        freq = value * 1e6 if value is not None else None
        try:
            stamp = datetime.fromisoformat(str(row['datetime']).replace('Z', '+00:00'))
            timestamp = stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).timestamp()
        except (KeyError, ValueError, OverflowError, OSError):
            return None
    return Position(serial.strip()[:48], str(row.get('subtype') or row.get('model' if local else 'type') or '—')[:48],
                    lat, lon, number(row.get('altitude' if local else 'alt')),
                    round(freq) if freq is not None and 500000 <= freq <= 1766000000 else None,
                    timestamp, 'auto_rx · UDP' if local else 'SondeHub')


def from_sondehub(data):
    if not isinstance(data, dict):
        raise ValueError('SondeHub zwrócił nieoczekiwany format.')
    return [item for serial, row in data.items()
            if isinstance(row, dict) and (item := position(row, serial)) is not None]


def from_udp(payload):
    try:
        row = json.loads(payload)
    except (ValueError, UnicodeError):
        return None
    if isinstance(row, dict) and row.get('type') == 'PAYLOAD_SUMMARY':
        return position(row, row.get('callsign'), local=True)
    return None


def fetch(lat, lon, radius_km):
    query = urlencode(dict(lat=lat, lon=lon, distance=round(radius_km * 1000), last=21600))
    request = Request('https://api.v2.sondehub.org/sondes?' + query,
                      headers={'User-Agent':'RadioMesh IQ radiosonde viewer', 'Accept':'application/json'})
    with urlopen(request, timeout=12) as response:
        return from_sondehub(json.loads(response.read(2_000_000)))


def distance_bearing(origin, target):
    lat, lon = map(math.radians, origin)
    end_lat, end_lon = map(math.radians, target)
    delta = end_lon - lon
    a = math.sin((end_lat-lat)/2)**2 + math.cos(lat)*math.cos(end_lat)*math.sin(delta/2)**2
    distance = 12742 * math.asin(math.sqrt(min(1., a)))
    x = math.sin(delta) * math.cos(end_lat)
    y = math.cos(lat)*math.sin(end_lat) - math.sin(lat)*math.cos(end_lat)*math.cos(delta)
    bearing = math.degrees(math.atan2(x, y)) % 360 if distance > .001 else None
    return distance, bearing
