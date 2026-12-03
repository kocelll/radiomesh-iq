"""APRS-IS: optional iGate (radio -> APRS-IS) and a receive-only feed for the map (APRS-IS -> map).

iGate: positions heard on the radio go to APRS-IS (and so to aprs.fi).

Off by default. Needs the operator's own callsign and APRS-IS passcode.
Sends only positions with a valid checksum (AX.25 CRC, MeshCom FCS, LoRa CRC),
at most one line per station a minute, never frames that came from the
internet (TCPIP / NOGATE / RFONLY / qA*), and never anything else.
Approach as in MeshCom RadioMesh (PhoneGateway, TCP 14580); own code (MIT).

Map feed (Feed): reads stations around one point from APRS-IS with a range filter
(r/lat/lon/km). Read-only login (passcode -1), sends nothing but the login line.
aprs.fi itself has no area API (lookups by callsign only, no collecting), so the
map reads the same network aprs.fi reads.
"""
import json
import queue
import re
import socket
import threading
import time
import urllib.parse

from platform_paths import user_data

VERSION = 'RadioMeshIQ 46.1'
DEFAULT_HOST, DEFAULT_PORT = 'euro.aprs2.net', 14580
MIN_GAP_S = 60
CALL = re.compile(r'[A-Z0-9]{1,6}(?:-[0-9]{1,2})?')
BLOCKED_PATH = ('TCPIP', 'TCPXX', 'NOGATE', 'RFONLY', 'QA')


def passcode(call):
    """The standard APRS-IS passcode of a callsign (public algorithm), to warn about typos."""
    base = call.upper().split('-')[0]
    value = 0x73E2
    for i in range(0, len(base), 2):
        value ^= ord(base[i]) << 8
        if i + 1 < len(base):
            value ^= ord(base[i + 1])
    return value & 0x7FFF


def aprs_fi_url(call):
    return 'https://aprs.fi/info/a/' + urllib.parse.quote(str(call).upper())


def line_for(record):
    """TNC2 line to upload for one received record, or None when it must not be gated."""
    proto = record.get('proto')
    source = str(record.get('from') or '').upper()
    if not CALL.fullmatch(source) or 'position' not in record and 'lat' not in record:
        return None
    if proto == 'aprs_afsk' and not record.get('ax25_crc_ok', True):
        return None
    if proto == 'meshcom' and record.get('fcs_ok') is False:
        return None
    if proto == 'meshcom' and record.get('meshcom_kind') != 'LoRa APRS':
        body = str(record.get('text') or '')
        if not re.match(r'\d{4}\.\d{2}[NS].\d{5}\.\d{2}[EW].', body):
            return None
        body = re.sub(r'[\x00-\x1f\x7f]', ' ', body).strip()[:200]
        return f'{source}>APRSMC:!{body}'
    if proto not in ('lora_aprs', 'aprs_afsk', 'meshcom'):
        return None
    path = [p.upper().rstrip('*') for p in str(record.get('path') or '').split(',') if p]
    if any(p.startswith(BLOCKED_PATH) for p in path):
        return None
    body = str(record.get('text') or '')
    if not body or '\r' in body or '\n' in body:
        return None
    head = source + '>' + str(record.get('to') or 'APRS').upper() + ''.join(',' + p for p in path)
    return f'{head}:{body}'


class Settings:
    PATH = 'aprs-is.json'

    def __init__(self, enabled=False, call='', code='', host=DEFAULT_HOST, port=DEFAULT_PORT):
        self.enabled, self.call, self.code, self.host, self.port = enabled, call, code, host, port

    @classmethod
    def load(cls):
        try:
            data = json.loads((user_data() / cls.PATH).read_text(encoding='utf-8'))
            return cls(bool(data.get('enabled')), str(data.get('call', '')), str(data.get('passcode', '')),
                       str(data.get('host', DEFAULT_HOST)), int(data.get('port', DEFAULT_PORT)))
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self):
        folder = user_data()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / self.PATH).write_text(json.dumps(dict(enabled=self.enabled, call=self.call, passcode=self.code,
                                                        host=self.host, port=self.port)), encoding='utf-8')

    def problem(self):
        if not self.enabled:
            return None
        if not CALL.fullmatch(self.call.upper()) or not re.search('[0-9]', self.call):
            return 'Wpisz swój znak krótkofalarski (np. SP5ABC albo SP5ABC-10).'
        if not re.fullmatch(r'\d{1,5}', self.code):
            return 'Wpisz passcode APRS-IS (liczba do 5 cyfr).'
        if not re.fullmatch(r'[A-Za-z0-9.-]{1,253}', self.host) or not 0 < self.port < 65536:
            return 'Nieprawidłowy serwer APRS-IS.'
        return None


class Gate:
    """Background uplink. ``offer(record)`` is cheap and never blocks reception."""

    def __init__(self, settings=None, connect=socket.create_connection):
        self.settings = settings or Settings.load()
        self.connect = connect
        self.lines = queue.Queue(64)
        self.last = {}
        self.state = 'Wyłączone'
        self.sent = self.dropped = 0
        self.generation = 0
        self.thread = None
        self.restart()

    def restart(self):
        self.generation += 1
        while not self.lines.empty():
            self.lines.get_nowait()
        problem = self.settings.problem()
        if not self.settings.enabled:
            self.state = 'Wyłączone'
            return
        if problem:
            self.state = problem
            return
        generation = self.generation
        self.thread = threading.Thread(target=self.run, args=(generation,), daemon=True, name='APRS-IS iGate')
        self.thread.start()

    def stop(self):
        self.generation += 1

    def offer(self, record, now=None):
        if not self.settings.enabled or self.settings.problem():
            return False
        line = line_for(record)
        if not line:
            return False
        now = time.monotonic() if now is None else now
        source = line.split('>', 1)[0]
        if source == self.settings.call.upper():
            return False
        if now - self.last.get(source, -1e9) < MIN_GAP_S:
            self.dropped += 1
            return False
        self.last[source] = now
        if len(self.last) > 2000:
            self.last.clear()
        try:
            self.lines.put_nowait(line)
        except queue.Full:
            self.dropped += 1
            return False
        return True

    def run(self, generation):
        s = self.settings
        while generation == self.generation:
            wait = 30
            try:
                self.state = 'Łączenie z ' + s.host
                with self.connect((s.host, s.port), 10) as sock:
                    sock.settimeout(.5)
                    buffer, logged_in, verified, started = b'', False, False, time.monotonic()
                    while generation == self.generation:
                        try:
                            chunk = sock.recv(4096)
                            if not chunk:
                                raise ConnectionError('closed')
                            buffer += chunk
                        except socket.timeout:
                            pass
                        while b'\n' in buffer:
                            raw, buffer = buffer.split(b'\n', 1)
                            text = raw.decode('utf-8', errors='replace').strip()
                            if text.startswith('#') and not logged_in:
                                sock.sendall(f'user {s.call.upper()} pass {s.code} vers {VERSION}\r\n'.encode('ascii'))
                                logged_in = True
                            elif text.startswith('# logresp'):
                                if ' verified' in text and 'unverified' not in text:
                                    verified = True
                                    self.state = 'Aktywne · ' + s.host
                                else:
                                    self.state = 'Passcode odrzucony – APRS-IS nie przyjmuje pakietów od ' + s.call.upper()
                                    wait = 300
                                    raise ConnectionError('unverified')
                        if not verified and time.monotonic() - started > 30:
                            raise ConnectionError('no login response')
                        while verified:
                            try:
                                line = self.lines.get_nowait()
                            except queue.Empty:
                                break
                            sock.sendall((line + '\r\n').encode('utf-8'))
                            self.sent += 1
            except Exception:
                if generation == self.generation and not self.state.startswith('Passcode'):
                    self.state = 'Brak połączenia z APRS-IS · ponawianie za 30 s'
            for _ in range(wait * 10):
                if generation != self.generation:
                    return
                time.sleep(.1)


# ---------------------------------------------------------------- map feed (receive only)
FEED_AGES = {'15 min': 900, '1 godz.': 3600, '6 godz.': 6 * 3600, '24 godz.': 24 * 3600}
FEED_RADII = ('25 km', '50 km', '100 km', '200 km', '500 km')
KEEP_S = 24 * 3600
MAX_STATIONS = 6000
READ_ONLY_CALL = 'N0CALL'


def mic_e(dest, body):
    """Position of a Mic-E report (`/' type), or None. Latitude from the destination field."""
    dest = dest.split('-')[0].upper()
    if len(dest) < 6 or len(body) < 9 or body[0] not in "`'\x1c\x1d":
        return None
    digits = []
    for ch in dest[:6]:
        if ch.isdigit():
            digits.append(ord(ch) - 48)
        elif 'A' <= ch <= 'J':
            digits.append(ord(ch) - 65)
        elif 'P' <= ch <= 'Y':
            digits.append(ord(ch) - 80)
        elif ch in 'KLZ':
            digits.append(0)
        else:
            return None
    lat = digits[0] * 10 + digits[1] + (digits[2] * 10 + digits[3] + (digits[4] * 10 + digits[5]) / 100) / 60
    north, offset, west = 'P' <= dest[3] <= 'Z', 'P' <= dest[4] <= 'Z', 'P' <= dest[5] <= 'Z'
    d = ord(body[1]) - 28 + (100 if offset else 0)
    if 180 <= d <= 189:
        d -= 80
    elif 190 <= d <= 199:
        d -= 190
    m = ord(body[2]) - 28
    if m >= 60:
        m -= 60
    h = ord(body[3]) - 28
    lon = d + (m + h / 100) / 60
    if not (0 <= lat <= 90 and 0 <= lon <= 180 and 0 <= h < 100):
        return None
    return dict(latitude=lat if north else -lat, longitude=-lon if west else lon,
                symbol=body[7], symbol_table=body[8]), body[9:]


def station_from_line(text):
    """Station with a position from one APRS-IS line, or None (server comments, no position, bad data)."""
    from aprs import enrich, position
    if not text or text.startswith('#'):
        return None
    m = re.fullmatch(r'([A-Za-z0-9-]{1,9})>([^:]{1,200}):(.+)', text.strip('\r\n'), re.S)
    if not m:
        return None
    source, header, body = m.groups()
    dest, *path = header.split(',')
    if body[:1] == '}':                                     # third-party: read the inner packet
        return station_from_line(body[1:])
    name, kind, parsed = source.upper(), 'stacja', None
    if body[:1] in "`'\x1c\x1d":
        parsed = mic_e(dest, body)
    else:
        r = enrich(dict(proto='lora_aprs', text=body, **{'from': source, 'to': dest}))
        if 'position' in r:
            parsed = r['position'], r.get('comment', '')
            if r.get('object_name'):
                name, kind = r['object_name'].strip(), 'obiekt'
                if not r.get('object_alive', True):
                    return dict(name=name, deleted=True)
            elif r.get('item_name'):
                name, kind = r['item_name'].strip(), 'obiekt'
        elif body[:1] in '!=' and position(body[1:]):
            parsed = position(body[1:])
    if not parsed:
        return None
    where, comment = parsed
    lat, lon = where['latitude'], where['longitude']
    if not (-85 <= lat <= 85 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return dict(name=name, source=source.upper(), lat=lat, lon=lon, kind=kind,
                symbol=where.get('symbol_table', '/') + where.get('symbol', ''),
                comment=re.sub(r'[\x00-\x1f\x7f]', ' ', str(comment or ''))[:120].strip(),
                path=','.join(path))


class Feed:
    """Background reader of APRS-IS around one point. ``snapshot(age)`` is cheap, for drawing."""

    def __init__(self, connect=socket.create_connection, clock=time.time):
        self.connect, self.clock = connect, clock
        self.stations = {}
        self.lock = threading.Lock()
        self.state = 'Wyłączone'
        self.generation = 0
        self.version = 0
        self.received = 0
        self.center, self.radius_km = None, 100
        self.host, self.port, self.call = DEFAULT_HOST, DEFAULT_PORT, READ_ONLY_CALL

    @property
    def running(self):
        return self.center is not None

    def start(self, lat, lon, radius_km, call=None, host=None, port=None):
        self.generation += 1
        self.center, self.radius_km = (round(lat, 3), round(lon, 3)), int(radius_km)
        call = str(call or '').upper()
        self.call = call if CALL.fullmatch(call) and re.search('[0-9]', call) else READ_ONLY_CALL
        self.host, self.port = host or DEFAULT_HOST, int(port or DEFAULT_PORT)
        generation = self.generation
        threading.Thread(target=self.run, args=(generation,), daemon=True, name='APRS-IS mapa').start()

    def stop(self):
        self.generation += 1
        self.center = None
        self.state = 'Wyłączone'

    def login_line(self):
        lat, lon = self.center
        return f'user {self.call} pass -1 vers {VERSION} filter r/{lat:.3f}/{lon:.3f}/{self.radius_km}'

    def add_line(self, text, now=None):
        station = station_from_line(text)
        if not station:
            return False
        now = self.clock() if now is None else now
        with self.lock:
            if station.get('deleted'):
                self.stations.pop(station['name'], None)
            else:
                old = self.stations.get(station['name'])
                station.update(time=now, count=(old['count'] + 1) if old else 1,
                               first=old['first'] if old else now)
                self.stations[station['name']] = station
            self.received += 1
            if len(self.stations) > MAX_STATIONS or self.received % 200 == 0:
                limit = now - KEEP_S
                keep = sorted((s for s in self.stations.values() if s['time'] >= limit),
                              key=lambda s: s['time'])[-MAX_STATIONS:]
                self.stations = {s['name']: s for s in keep}
            self.version += 1
        return True

    def snapshot(self, max_age, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            return [dict(s) for s in self.stations.values() if now - s['time'] <= max_age]

    def clear(self):
        with self.lock:
            self.stations.clear()
            self.version += 1

    def run(self, generation):
        wait = 10
        while generation == self.generation:
            try:
                self.state = 'Łączenie z ' + self.host
                with self.connect((self.host, self.port), 10) as sock:
                    sock.settimeout(.5)
                    buffer, logged_in, started, last = b'', False, time.monotonic(), time.monotonic()
                    while generation == self.generation:
                        try:
                            chunk = sock.recv(8192)
                            if not chunk:
                                raise ConnectionError('closed')
                            buffer += chunk
                            last = time.monotonic()
                        except socket.timeout:
                            if time.monotonic() - last > 120:   # servers send a comment every ~20 s
                                raise ConnectionError('silent')
                        while b'\n' in buffer:
                            raw, buffer = buffer.split(b'\n', 1)
                            text = raw.decode('utf-8', errors='replace').strip()
                            if text.startswith('#'):
                                if not logged_in:
                                    sock.sendall((self.login_line() + '\r\n').encode('ascii'))
                                    logged_in = True
                                elif text.startswith('# logresp'):
                                    self.state = f'Odbiór · {self.host} · {self.radius_km} km'
                                continue
                            self.add_line(text)
                        if not logged_in and time.monotonic() - started > 30:
                            raise ConnectionError('no banner')
                        wait = 10
            except Exception:
                if generation == self.generation:
                    self.state = f'Brak połączenia z APRS-IS · ponawianie za {wait} s'
            for _ in range(wait * 10):
                if generation != self.generation:
                    return
                time.sleep(.1)
            wait = min(120, wait * 2)


class MapSettings:
    """Map feed choices, kept next to the iGate settings."""
    PATH = 'aprs-is-map.json'

    def __init__(self, enabled=False, radius='100 km', age='1 godz.', center=None):
        self.enabled, self.radius, self.age, self.center = enabled, radius, age, center

    @classmethod
    def load(cls):
        try:
            d = json.loads((user_data() / cls.PATH).read_text(encoding='utf-8'))
            center = d.get('center')
            center = (float(center[0]), float(center[1])) if center else None
            return cls(bool(d.get('enabled')), d.get('radius') if d.get('radius') in FEED_RADII else '100 km',
                       d.get('age') if d.get('age') in FEED_AGES else '1 godz.', center)
        except (OSError, ValueError, TypeError, IndexError):
            return cls()

    def save(self):
        try:
            folder = user_data()
            folder.mkdir(parents=True, exist_ok=True)
            (folder / self.PATH).write_text(json.dumps(dict(enabled=self.enabled, radius=self.radius,
                                                            age=self.age, center=self.center)), encoding='utf-8')
        except OSError:
            pass


def dialog(parent, gate):
    """Settings window: iGate on/off, callsign, passcode, server, live status."""
    import tkinter as tk
    from tkinter import ttk
    import webbrowser
    s = gate.settings
    w = tk.Toplevel(parent)
    w.title('RadioMesh IQ — APRS-IS / aprs.fi')
    w.after(50, lambda: (w.lift(), w.focus_force()))
    f = ttk.Frame(w, padding=12)
    f.pack(fill='both', expand=True)
    ttk.Label(f, text='APRS-IS i aprs.fi', style='Title.TLabel').pack(anchor='w')
    ttk.Label(f, wraplength=460, text=(
        'Wysyła do sieci APRS-IS pozycje stacji usłyszanych przez radio (APRS AFSK 144,800, LoRa APRS, '
        'MeshCom) — trafiają wtedy na aprs.fi. Tylko pozycje z poprawną sumą kontrolną, najwyżej jedna '
        'na stację na minutę; wiadomości i ramki z internetu nie są wysyłane. Domyślnie wyłączone. '
        'Wymaga własnego znaku krótkofalarskiego i passcode APRS-IS.')).pack(anchor='w', pady=(4, 8))
    enabled = tk.BooleanVar(value=s.enabled)
    call, code, host, port = (tk.StringVar(value=v) for v in (s.call, s.code, s.host, str(s.port)))
    ttk.Checkbutton(f, text='Włącz iGate (wysyłaj usłyszane pozycje do APRS-IS)', variable=enabled).pack(anchor='w')
    grid = ttk.Frame(f)
    grid.pack(fill='x', pady=6)
    for row, (label, var, width, secret) in enumerate((('Znak (z SSID, np. SP5ABC-10)', call, 14, False),
                                                       ('Passcode APRS-IS', code, 8, True),
                                                       ('Serwer', host, 22, False), ('Port', port, 7, False))):
        ttk.Label(grid, text=label).grid(row=row, column=0, sticky='w', pady=2)
        ttk.Entry(grid, textvariable=var, width=width, show='•' if secret else '').grid(row=row, column=1, sticky='w', padx=6)
    hint = tk.StringVar()
    ttk.Label(f, textvariable=hint, style='MainMuted.TLabel', wraplength=460).pack(anchor='w')
    status = tk.StringVar()
    ttk.Label(f, textvariable=status).pack(anchor='w', pady=(6, 0))
    note = tk.StringVar()
    ttk.Label(f, textvariable=note, wraplength=460).pack(anchor='w')

    def check(*_):
        c = call.get().strip().upper()
        if c and code.get().strip().isdigit() and CALL.fullmatch(c) and int(code.get()) != passcode(c):
            hint.set('Uwaga: ten passcode nie pasuje do znaku — serwer nie przyjmie pakietów.')
        else:
            hint.set('')
    for v in (call, code):
        v.trace_add('write', check)
    check()

    def apply():
        try:
            number = int(port.get())
        except ValueError:
            note.set('Port musi być liczbą.')
            return
        gate.stop()
        gate.settings = Settings(enabled.get(), call.get().strip().upper(), code.get().strip(), host.get().strip(), number)
        problem = gate.settings.problem()
        if problem:
            note.set(problem)
            return
        try:
            gate.settings.save()
        except OSError as error:
            note.set('Nie zapisano ustawień: ' + str(error))
            return
        gate.restart()
        note.set('Zapisano.' if gate.settings.enabled else 'Zapisano. iGate wyłączony.')

    def refresh():
        if not w.winfo_exists():
            return
        status.set(f'Stan: {gate.state} · wysłane: {gate.sent} · pominięte: {gate.dropped}')
        w.after(1000, refresh)
    buttons = ttk.Frame(f)
    buttons.pack(fill='x', pady=(10, 0))
    ttk.Button(buttons, text='Zapisz i zastosuj', style='MainStart.TButton', command=apply).pack(side='left')
    ttk.Button(buttons, text='Otwórz aprs.fi', command=lambda: webbrowser.open('https://aprs.fi/')).pack(side='left', padx=6)
    ttk.Button(buttons, text='Zamknij', command=w.destroy).pack(side='right')
    refresh()
    w.update_idletasks()
    w.minsize(w.winfo_reqwidth(), w.winfo_reqheight())
    return w
