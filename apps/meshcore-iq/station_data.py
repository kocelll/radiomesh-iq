"""Polish amateur repeaters and FM broadcast transmitters for the station catalogue, spectrum labels and map (UX53-r31).

Repeaters: przemienniki.eu (SQ8W) joined with przemienniki.net (PZK) – copies kept daily in
github.com/przemienniki/baza-przemiennikow (SP5GOF). Data stays with those sites; we credit them in the program.
FM: UKE (Urząd Komunikacji Elektronicznej) public register of FM reservations, 87.5–108 MHz.
Both lists are bundled (work offline); repeaters can be refreshed from the internet.
"""
import csv
import io
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

REPEATER_SOURCES = {
    'przemienniki.eu': 'https://przemienniki.eu/',
    'przemienniki.net': 'https://przemienniki.net/',
}
MIRROR = 'https://raw.githubusercontent.com/przemienniki/baza-przemiennikow/master/'
UKE_FM = 'https://bip.uke.gov.pl/rezerwacje-czestotliwosci/rezerwacje-radiofoniczne-tresci/87-5-108-mhz,2.html'
ACTIVE = {'working', 'testing', 'unverified'}
DIGITAL = {'dmr': 'DMR', 'c4fm': 'C4FM', 'dstar': 'D-STAR', 'tetra': 'TETRA', 'apco25': 'P25', 'nxdn': 'NXDN',
           'm17': 'M17', 'sqlink': 'SQLink', 'atv': 'ATV'}


# --- repeaters --------------------------------------------------------------------------------------------
def band_of(hz):
    for low, high, name in ((28e6, 29.7e6, '10 m'), (50e6, 52e6, '6 m'), (70e6, 70.5e6, '4 m'), (144e6, 146e6, '2 m'),
                            (430e6, 440e6, '70 cm'), (1240e6, 1300e6, '23 cm')):
        if low <= hz <= high:
            return name
    return 'inne'


def from_eu(data):
    out = []
    for item in data:
        try:
            tx = round(float(item['tx_frequency']) * 1e6)
            rx = round(float(item.get('rx_frequency') or 0) * 1e6) or tx
        except (TypeError, ValueError, KeyError):
            continue
        lat, lon = (item.get('coordinates') or (None, None))[:2]
        out.append(dict(call=item.get('callsign', '').upper(), tx=tx, rx=rx, modes=[m.lower() for m in item.get('modes', [])],
                        ctcss=item.get('rx_ctcss') or item.get('tx_ctcss') or None, tone1750=bool(item.get('rx_1750')),
                        status=item.get('status', ''), lat=lat, lon=lon, qth=item.get('qth') or '',
                        locator=item.get('locator') or '', networks=item.get('networks') or [], source='przemienniki.eu'))
    return out


def from_net(text):
    out = []
    if isinstance(text, bytes):
        text = text.decode('utf-8', 'replace')
    root = ET.fromstring(text.strip())
    for item in root.iter('repeater'):
        if (item.findtext('country') or '').lower() != 'pl':
            continue
        qrg = {q.get('type'): q.text for q in item.findall('qrg')}
        try:
            tx = round(float(qrg.get('tx')) * 1e6)
            rx = round(float(qrg.get('rx') or qrg.get('tx')) * 1e6)
        except (TypeError, ValueError):
            continue
        ctcss = {c.get('type'): c.text for c in item.findall('ctcss')}
        location = item.find('location')
        def number(tag):
            try:
                return float(location.findtext(tag)) if location is not None else None
            except (TypeError, ValueError):
                return None
        status = (item.findtext('status') or '').lower()
        mode = (item.findtext('mode') or '').lower().replace('dstar/dv', 'dstar').replace('c4fm/fusion', 'c4fm')
        modes = [m for m in re.split(r'[/+, ]+', mode) if m]
        try:
            tone = float(ctcss.get('rx') or ctcss.get('tx')) if (ctcss.get('rx') or ctcss.get('tx')) else None
        except ValueError:
            tone = None
        out.append(dict(call=(item.findtext('qra') or '').upper(), tx=tx, rx=rx, modes=modes or ['fm'], ctcss=tone,
                        tone1750='1750' in (item.findtext('activation') or ''), status=status,
                        lat=number('latitude'), lon=number('longitude'), qth=(item.findtext('qth') or '').strip(),
                        locator=location.findtext('locator') if location is not None else '', networks=[],
                        source='przemienniki.net'))
    return out


def merge(eu, net):
    """przemienniki.eu first (current); przemienniki.net adds what eu does not have (same call + output)."""
    seen = {(r['call'], round(r['tx'] / 1000)) for r in eu}
    merged = list(eu)
    for r in net:
        if (r['call'], round(r['tx'] / 1000)) not in seen:
            merged.append(r)
            seen.add((r['call'], round(r['tx'] / 1000)))
    return sorted((r for r in merged if r['status'] in ACTIVE and r['call']), key=lambda r: (r['tx'], r['call']))


# --- FM broadcast (UKE) --------------------------------------------------------------------------------------
def dms(text):
    numbers = [float(n) for n in re.findall(r'\d+(?:[.,]\d+)?', (text or '').replace(',', '.'))]
    if not numbers:
        return None
    degrees, minutes, seconds = (numbers + [0, 0])[:3]
    return round(degrees + minutes / 60 + seconds / 3600, 5)


GENERIC = {'program regionalny', 'program 1', 'program 2', 'program 3', 'pr i', 'pr ii', 'pr iii'}
PUBLIC = {'pr i': 'Polskie Radio Jedynka', 'program 1': 'Polskie Radio Jedynka', 'pr ii': 'Polskie Radio Dwójka',
          'program 2': 'Polskie Radio Dwójka', 'pr iii': 'Polskie Radio Trójka', 'program 3': 'Polskie Radio Trójka',
          'program 4 - polskie radio 24': 'Polskie Radio 24'}


def program_name(program, broadcaster):
    key = program.strip().casefold()
    if key in PUBLIC and 'polskie radio' in broadcaster.casefold() and 'region' not in broadcaster.casefold():
        return PUBLIC[key]
    if key in GENERIC:
        quoted = re.findall(r'[„"]([^”"]+)[”"]', broadcaster)
        if quoted:
            return quoted[-1].strip()
        named = re.findall(r'Radio [A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż]+(?: [A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż]+)?', broadcaster)
        return named[-1] if named else broadcaster
    return clean(program)


def clean(name):
    name = re.sub(r'\s*(S\.\s?A\.?|Sp\. z o\.o\.)?\s*(w likwidacji)?\.?\s*$', '', name.strip())
    if name.startswith('Polskie Radio') and ' - ' in name:
        tail = name.split(' - ')[-1].strip()
        named = re.findall(r'Radio [A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż]+(?: [A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż]+)?', tail)
        return named[-1] if named else tail
    return name


def from_uke(text):
    rows = list(csv.reader(io.StringIO(text), delimiter=';'))
    head = rows[0]
    col = {name: index for index, name in enumerate(head)}
    out = []
    for row in rows[1:]:
        if len(row) < len(head) - 40 or 'cofni' in row[col['Status']].casefold():
            continue
        try:
            hz = round(float(row[col['F [MHz]']].replace(',', '.')) * 1e6)
            erp = float(row[col['ERP[kW]']].replace(',', '.') or 0)
        except ValueError:
            continue
        out.append(dict(hz=hz, program=program_name(row[col['Program']], row[col['Nadawca/Wnioskodawca']]),
                        place=row[col['Lokalizacja stacji']].strip() or row[col['Nazwa stacji']].strip(),
                        region=row[col['Województwo']].strip().title(), lon=dms(row[col['Dł. geogr.']]),
                        lat=dms(row[col['Sz. geogr.']]), erp=erp, id=row[col['Identyfikator']]))
    return sorted(out, key=lambda r: (r['hz'], r['place']))


UKE_DAB = 'https://bip.uke.gov.pl/pozwolenia-radiowe/wykaz-pozwolen-radiowych-tresci/stacje-radiofoniczne,4.html'


def mux_name(name):
    """'MUXR-ExpWARSZAWA' -> 'MUX eksperymentalny Warszawa'; other names as they are."""
    name = (name or '').strip()
    if name.upper().startswith('MUXR-EXP'):
        return 'MUX eksperymentalny ' + name[8:].strip().title()
    return name


def from_uke_dab(text):
    """UKE list of DAB+ transmitter permits (pozwolenia_dab_r_*.csv) -> transmitters (UX53-r42)."""
    rows = list(csv.reader(io.StringIO(text), delimiter=';'))
    head = rows[0]
    col = {name: index for index, name in enumerate(head)}
    out = []
    for row in rows[1:]:
        if len(row) < len(head) - 40 or 'cofni' in row[col['Status']].casefold():
            continue
        block = row[col['Kanał/blok częstotliwościowy']].strip().upper()
        try:
            erp = float(row[col['ERP[kW]']].replace(',', '.') or 0)
        except ValueError:
            erp = 0.0
        lat, lon = dms(row[col['Sz.geogr. (WGS84)']]), dms(row[col['Dł.geogr. (WGS84)']])
        if not re.fullmatch(r'\d{1,2}[A-N]', block) or lat is None or lon is None:
            continue
        out.append(dict(block=block, mux=mux_name(row[col['Nazwa multipleksu']]), operator=clean(row[col['Wnioskodawca']]),
                        name=row[col['Nazwa stacji']].strip(), place=row[col['Lokalizacja stacji']].strip(),
                        region=row[col['Województwo']].strip().title(), lat=lat, lon=lon, erp=erp,
                        experimental='eksperym' in row[col['Status']].casefold()))
    return sorted(out, key=lambda r: (r['mux'], r['block'], r['name']))


# --- home location and distance ------------------------------------------------------------------------------
def locator_position(text):
    """Maidenhead locator (4 or 6 characters) -> centre (lat, lon), or None."""
    text = text.strip().upper()
    if not re.fullmatch(r'[A-R]{2}\d{2}([A-X]{2})?', text):
        return None
    lon = (ord(text[0]) - 65) * 20 - 180 + int(text[2]) * 2
    lat = (ord(text[1]) - 65) * 10 - 90 + int(text[3])
    if len(text) == 6:
        lon += (ord(text[4]) - 65) * 5 / 60 + 2.5 / 60
        lat += (ord(text[5]) - 65) * 2.5 / 60 + 1.25 / 60
    else:
        lon += 1
        lat += .5
    return round(lat, 4), round(lon, 4)


def parse_position(text):
    """'KO02MD', '52.23, 21.01' or '52.23 21.01' -> (lat, lon) or None."""
    text = (text or '').strip()
    found = locator_position(text)
    if found:
        return found
    numbers = re.findall(r'-?\d+(?:[.,]\d+)?', text)
    if len(numbers) == 2:
        lat, lon = (float(n.replace(',', '.')) for n in numbers)
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    return None


def distance_km(a, b):
    if not a or not b or None in (*a, *b):
        return None
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def home():
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        value = data.get('home_position') if isinstance(data, dict) else None
    except (OSError, ValueError):
        value = None
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(isinstance(v, (int, float)) for v in value):
        return tuple(value)
    return None


def home_name():
    """Name of the place chosen as home (UX53-r41), or ''."""
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        value = data.get('home_name') if isinstance(data, dict) else None
    except (OSError, ValueError):
        value = None
    return str(value) if value and data.get('home_position') else ''


def set_home(position, name=None):
    import preferences
    target = preferences.path()
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    data['home_position'] = list(position) if position else None
    data['home_name'] = str(name) if position and name else None
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix('.home.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(target)


# --- files -------------------------------------------------------------------------------------------------------
def bundled(name):
    from platform_paths import resource
    return resource(name)


def user_copy():
    import os
    if os.environ.get('RADIOMESH_SETTINGS_PATH'):
        return Path(os.environ['RADIOMESH_SETTINGS_PATH']).parent / 'repeaters-pl.json'
    from platform_paths import user_data
    return user_data() / 'repeaters-pl.json'


_cache = {}


def repeaters():
    """Newest of the bundled list and a list refreshed from the internet."""
    if 'repeaters' not in _cache:
        best = None
        for path in (user_copy(), bundled('repeaters-pl.json')):
            try:
                data = json.loads(Path(path).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if best is None or data.get('date', '') > best.get('date', ''):
                best = data
        _cache['repeaters'] = best or dict(date='', items=[])
    return _cache['repeaters']


def fm_stations():
    if 'fm' not in _cache:
        try:
            _cache['fm'] = json.loads(Path(bundled('fm-pl.json')).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            _cache['fm'] = dict(date='', items=[])
    return _cache['fm']


def refresh_repeaters(fetch=None):
    """Download both lists from the daily GitHub copy and save them for this user. Returns the item count."""
    import time
    from urllib.request import Request
    if fetch is None:
        from network_http import urlopen

        def fetch(url):
            with urlopen(Request(url, headers={'User-Agent': 'RadioMesh-IQ (+https://radiomesh.pl)'}), timeout=30) as r:
                return r.read(20 * 1024 * 1024)
    eu = from_eu(json.loads(fetch(MIRROR + 'przemienniki-eu.json')))
    net = from_net(fetch(MIRROR + 'przemienniki-net.xml'))
    items = merge(eu, net)
    if len(items) < 50:
        raise ValueError('Pobrana lista przemienników jest podejrzanie krótka – zostaje poprzednia.')
    data = dict(date=time.strftime('%Y-%m-%d'), items=items)
    target = user_copy()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    _cache.pop('repeaters', None)
    return len(items)


# --- catalogue rows ----------------------------------------------------------------------------------------
def repeater_rows():
    data = repeaters()
    if _cache.get('rows_of') is not data:
        _cache['rows'] = _repeater_rows()
        _cache['rows_of'] = data
    return _cache['rows']


def _repeater_rows():
    rows = []
    for r in repeaters()['items']:
        digital = [DIGITAL[m] for m in r['modes'] if m in DIGITAL]
        analog = 'fm' in r['modes'] or not digital
        band = band_of(r['tx'])
        group = {'2 m': 'Przemienniki 2 m', '70 cm': 'Przemienniki 70 cm'}.get(band, 'Przemienniki inne')
        access = []
        if r.get('ctcss'):
            access.append(f"CTCSS {r['ctcss']} Hz")
        if r.get('tone1750'):
            access.append('ton 1750 Hz')
        shift = (r['rx'] - r['tx']) / 1e6
        kinds = ('FM' if analog else '') + (' + ' if analog and digital else '') + '/'.join(digital)
        settings = ('Wyjście przemiennika · NFM · filtr 12,5 kHz' if analog else
                    f"{'/'.join(digital)} – tylko podgląd na widmie (program nie dekoduje)")
        kind = (f"{r['qth']} · {kinds} · wejście {r['rx'] / 1e6:.4f} MHz ({shift:+.1f})"
                + (f" · {', '.join(access)}" if access else '') + (f" · {r['locator']}" if r.get('locator') else ''))
        rows.append(dict(frequency=r['tx'], group=group, name=f"{r['call']} · {r['qth']}" + ('' if analog else f" ({'/'.join(digital)})"),
                         mode='NFM', settings=settings, kind=kind, source=r['source'], url=REPEATER_SOURCES[r['source']],
                         step='12,5 kHz', filter_hz=12500, lat=r.get('lat'), lon=r.get('lon'), digital=not analog,
                         callsign=r['call']))
    return rows


def dab_transmitters():
    if 'dab' not in _cache:
        try:
            _cache['dab'] = json.loads(Path(bundled('dab-pl.json')).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            _cache['dab'] = dict(date='', items=[])
    return _cache['dab']


def fm_rows():
    rows = []
    for r in fm_stations()['items']:
        rows.append(dict(frequency=r['hz'], group='Radio UKF', name=f"{r['program']} · {r['place']}", mode='WFM',
                         settings='Szerokie FM · filtr 160 kHz', kind=f"{r['region']} · ERP {r['erp']:g} kW",
                         source='UKE', url=UKE_FM, step='100 kHz', lat=r.get('lat'), lon=r.get('lon'), erp=r['erp']))
    return rows


def near(row, position, limit_km):
    """Located rows only when within limit_km of the home position; rows without position always pass."""
    if position is None or row.get('lat') is None:
        return True
    d = distance_km(position, (row['lat'], row['lon']))
    return d is not None and d <= limit_km


if __name__ == '__main__':
    # Build the bundled lists: python station_data.py <baza-przemiennikow folder> <UKE rezerwacje_ukf_r.csv>
    import sys
    import time
    folder = Path(sys.argv[1])
    eu = from_eu(json.loads((folder / 'przemienniki-eu.json').read_text(encoding='utf-8')))
    net = from_net((folder / 'przemienniki-net.xml').read_text(encoding='utf-8'))
    items = merge(eu, net)
    Path('repeaters-pl.json').write_text(json.dumps(dict(date=time.strftime('%Y-%m-%d'), items=items), ensure_ascii=False), encoding='utf-8')
    fm = from_uke(Path(sys.argv[2]).read_text(encoding='cp1250'))
    Path('fm-pl.json').write_text(json.dumps(dict(date=re.findall(r'\d{4}-\d{2}-\d{2}', sys.argv[2])[0], items=fm), ensure_ascii=False), encoding='utf-8')
    print(len(eu), len(net), len(items), len(fm))
