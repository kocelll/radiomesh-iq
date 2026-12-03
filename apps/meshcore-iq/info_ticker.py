"""Scrolling information bar for the Transceiver look (UX53-r28).

Sources (public data, credited in the bar itself):
- NOAA SWPC: planetary Kp index and 10.7 cm solar flux (US Government work, public domain).
- Open-Meteo: current weather (data under CC BY 4.0, attribution "Open-Meteo.com").
- USGS: earthquakes M4.5+ of the last day (US Government work, public domain).
The HF estimate is our own rough rule from SFI and Kp, not a forecast.
Nothing is sent but the chosen coordinates (Open-Meteo); no IP-based location lookup.
"""
import json, math, threading, time
import tkinter as tk
from tkinter import ttk
from urllib.request import Request

SOURCES = (('space', 'Pogoda kosmiczna (NOAA SWPC)'), ('hf', 'Propagacja KF (szacunek)'),
           ('weather', 'Pogoda (Open-Meteo)'), ('quakes', 'Trzęsienia ziemi (USGS)'), ('local', 'Ostatni pakiet sieci mesh'))
SPEEDS = {'Wolno': 0.8, 'Średnio': 1.5, 'Szybko': 2.6}
REFRESH = 15 * 60
DEFAULT_PLACE = (52.23, 21.01, 'Warszawa')
WEATHER = {0: 'bezchmurnie', 1: 'prawie bezchmurnie', 2: 'częściowe zachmurzenie', 3: 'pochmurno', 45: 'mgła', 48: 'szadź',
           51: 'mżawka', 53: 'mżawka', 55: 'gęsta mżawka', 61: 'słaby deszcz', 63: 'deszcz', 65: 'ulewa',
           66: 'marznący deszcz', 67: 'marznący deszcz', 71: 'słaby śnieg', 73: 'śnieg', 75: 'intensywny śnieg', 77: 'ziarna śniegu',
           80: 'przelotny deszcz', 81: 'przelotny deszcz', 82: 'gwałtowny deszcz', 85: 'przelotny śnieg', 86: 'przelotny śnieg',
           95: 'burza', 96: 'burza z gradem', 99: 'burza z gradem'}


def _prefs():
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_settings():
    value = _prefs().get('ticker', {})
    value = value if isinstance(value, dict) else {}
    sources = value.get('sources')
    place = value.get('place')
    ok_place = (isinstance(place, list) and len(place) == 3 and all(isinstance(v, (int, float)) for v in place[:2])
                and -90 <= place[0] <= 90 and -180 <= place[1] <= 180)
    return dict(enabled=value.get('enabled', True) is not False,
                sources=[s for s in sources if s in dict(SOURCES)] if isinstance(sources, list) else [k for k, _ in SOURCES],
                speed=value.get('speed') if value.get('speed') in SPEEDS else 'Średnio',
                place=tuple(place) if ok_place else DEFAULT_PLACE)


def save_settings(settings):
    import preferences
    target = preferences.path()
    try:
        data = _prefs()
        data['ticker'] = dict(enabled=bool(settings['enabled']), sources=list(settings['sources']),
                              speed=settings['speed'], place=list(settings['place']))
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.ticker.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


def fetch_json(url, timeout=8):
    from network_http import urlopen
    request = Request(url, headers={'User-Agent': 'RadioMesh-IQ (+https://radiomesh.pl)'})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read(2_000_000).decode('utf-8'))


def latest_kp(rows):
    """Last value of the planetary Kp table (header row first, or a list of dicts)."""
    for row in reversed(rows or []):
        try:
            value = row.get('kp_index', row.get('Kp')) if isinstance(row, dict) else row[1]
            return float(value)
        except (TypeError, ValueError, IndexError, KeyError):
            continue
    return None


def latest_flux(rows):
    best = None
    for row in rows or []:
        try:
            if best is None or str(row['time_tag']) > str(best['time_tag']):
                best = row
        except (TypeError, KeyError):
            continue
    try:
        return float(best['flux']) if best else None
    except (TypeError, KeyError, ValueError):
        return None


def hf_estimate(sfi, kp):
    """Rough HF picture from solar flux and Kp (our own rule of thumb)."""
    if sfi is None:
        return None
    day = '10–17 m' if sfi >= 150 else '12–20 m' if sfi >= 120 else '15–30 m' if sfi >= 90 else '20–40 m'
    night = '20–40 m' if sfi >= 120 else '40–80 m'
    field = ('spokojne pole' if kp is None or kp < 4 else 'pole niespokojne' if kp < 5
             else 'burza geomagnetyczna: słabsze KF')
    return f'KF (szacunek z SFI/Kp): dzień {day}, noc {night} · {field}'


def weather_text(data, name):
    try:
        current = data['current']
        temperature = round(float(current['temperature_2m']))
        wind = round(float(current['wind_speed_10m']))
        sky = WEATHER.get(int(current.get('weather_code', -1)), 'pogoda')
        return f'{name}: {temperature}°C, {sky}, wiatr {wind} km/h'
    except (TypeError, KeyError, ValueError):
        return None


def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(min(1., h)))


def quake_text(data, place):
    try:
        quakes = [(f['properties']['mag'], f['properties']['place'], f['geometry']['coordinates'])
                  for f in data['features'] if f['properties'].get('mag') is not None]
    except (TypeError, KeyError):
        return None
    if not quakes:
        return 'Trzęsienia ziemi M4.5+: brak w ciągu doby'
    mag, where, _ = max(quakes, key=lambda q: q[0])
    text = f'Najsilniejsze trzęsienie ziemi (doba): M{mag:.1f} — {where}'
    near = [(distance_km(place, (c[1], c[0])), m) for m, _, c in quakes]
    close = [item for item in near if item[0] <= 1500]
    if close:
        km, m = min(close)
        text += f' · najbliższe: M{m:.1f}, {km:.0f} km'
    return text


class Ticker(ttk.Frame):
    """Scrolling bar; data refreshed in a background thread every 15 minutes."""

    def __init__(self, parent, local_items=None):
        super().__init__(parent)
        self.settings = load_settings()
        self.local_items = local_items or (lambda: [])
        self.items = {}
        self.closed = False
        self.hover = False
        self.offset = 0.
        self.fetching = False
        self.fetched_at = 0.
        self.menu_button = ttk.Menubutton(self, text='Info ▾', width=6)
        self.menu_button.pack(side='left', padx=(0, 4))
        self.menu = tk.Menu(self.menu_button, tearoff=False)
        self.menu_button['menu'] = self.menu
        self.source_vars = {}
        for key, label in SOURCES:
            var = tk.BooleanVar(self, key in self.settings['sources'])
            self.source_vars[key] = var
            self.menu.add_checkbutton(label=label, variable=var, command=self.sources_changed)
        self.menu.add_separator()
        self.speed = tk.StringVar(self, self.settings['speed'])
        for name in SPEEDS:
            self.menu.add_radiobutton(label=f'Przewijanie: {name.lower()}', value=name, variable=self.speed, command=self.store)
        self.menu.add_command(label='Miejsce pogody…', command=self.ask_place)
        self.menu.add_command(label='Odśwież teraz', command=lambda: self.refresh(force=True))
        self.menu.add_separator()
        self.menu.add_command(label='Ukryj pasek (włączysz w „Więcej ▾”)', command=lambda: self.set_enabled(False))
        self.canvas = tk.Canvas(self, height=22, highlightthickness=0, bd=0)
        self.canvas.pack(side='left', fill='x', expand=True)
        self.text = self.canvas.create_text(0, 11, anchor='w', text='', font=('Segoe UI', 9, 'italic'))
        self.canvas.bind('<Enter>', lambda e: setattr(self, 'hover', True))
        self.canvas.bind('<Leave>', lambda e: setattr(self, 'hover', False))
        self.bind('<Destroy>', self.destroyed, add='+')
        self.after(40, self.scroll)
        self.after(500, self.refresh)

    def destroyed(self, event):
        if event.widget is self:
            self.closed = True

    def store(self):
        self.settings.update(speed=self.speed.get(), sources=[k for k, _ in SOURCES if self.source_vars[k].get()])
        save_settings(self.settings)

    def sources_changed(self):
        self.store()
        self.refresh(force=True)

    def set_enabled(self, value):
        self.settings['enabled'] = bool(value)
        save_settings(self.settings)
        if self.on_visibility:
            self.on_visibility()

    on_visibility = None

    def ask_place(self):
        from tkinter import simpledialog
        lat, lon, name = self.settings['place']
        answer = simpledialog.askstring('Miejsce pogody',
                                        'Nazwa; szerokość; długość (np. Warszawa; 52.23; 21.01)',
                                        initialvalue=f'{name}; {lat}; {lon}', parent=self)
        if not answer:
            return
        try:
            name, lat, lon = (part.strip() for part in answer.split(';'))
            lat, lon = float(lat.replace(',', '.')), float(lon.replace(',', '.'))
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
        except ValueError:
            from tkinter import messagebox
            messagebox.showerror('Miejsce pogody', 'Wpisz: nazwa; szerokość; długość, np. Warszawa; 52.23; 21.01', parent=self)
            return
        self.settings['place'] = (lat, lon, name or 'Pogoda')
        save_settings(self.settings)
        self.refresh(force=True)

    def enabled_sources(self):
        return [k for k, _ in SOURCES if self.source_vars[k].get()]

    def refresh(self, force=False):
        """Start a background download when due; reschedule itself."""
        if self.closed:
            return
        due = force or time.time() - self.fetched_at > REFRESH
        if due and not self.fetching and self.winfo_ismapped() and self.settings['enabled']:
            self.fetching = True
            sources = set(self.enabled_sources())
            place = self.settings['place']
            threading.Thread(target=self.download, args=(sources, place), daemon=True).start()
        if not force:
            self.after(60_000, self.refresh)

    def download(self, sources, place):
        items = {}
        try:
            if sources & {'space', 'hf'}:
                kp = sfi = None
                try:
                    kp = latest_kp(fetch_json('https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json'))
                    sfi = latest_flux(fetch_json('https://services.swpc.noaa.gov/json/f107_cm_flux.json'))
                except (OSError, ValueError):
                    items['space'] = 'Pogoda kosmiczna: brak danych (sprawdź internet)'
                if kp is not None or sfi is not None:
                    parts = ([f'SFI {sfi:.0f}'] if sfi is not None else []) + ([f'Kp {kp:.1f}'.replace('.', ',')] if kp is not None else [])
                    items['space'] = 'Słońce: ' + ' · '.join(parts)
                    items['hf'] = hf_estimate(sfi, kp)
            if 'weather' in sources:
                lat, lon, name = place
                try:
                    data = fetch_json('https://api.open-meteo.com/v1/forecast?latitude=%.4f&longitude=%.4f'
                                      '&current=temperature_2m,weather_code,wind_speed_10m&wind_speed_unit=kmh' % (lat, lon))
                    items['weather'] = weather_text(data, name)
                except (OSError, ValueError):
                    items['weather'] = f'{name}: brak danych pogody'
            if 'quakes' in sources:
                try:
                    items['quakes'] = quake_text(fetch_json(
                        'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson'), place[:2])
                except (OSError, ValueError):
                    items['quakes'] = 'Trzęsienia ziemi: brak danych'
        finally:
            def done():
                self.items = {k: v for k, v in items.items() if v}
                self.fetching = False
                self.fetched_at = time.time()
            try:
                self.after(0, done)
            except (RuntimeError, tk.TclError):
                pass

    def compose(self):
        sources = self.enabled_sources()
        parts = [self.items[k] for k in sources if k in self.items]
        if 'local' in sources:
            try:
                parts += [p for p in self.local_items() if p]
            except Exception:
                pass
        credits = [name for key, name in (('space', 'NOAA SWPC'), ('weather', 'Open-Meteo.com (CC BY 4.0)'), ('quakes', 'USGS'))
                   if key in sources and key in self.items]
        if credits:
            parts.append('Dane: ' + ', '.join(credits))
        return '   ◆   '.join(parts) if parts else 'Pasek informacji: pobieram dane…' if self.fetching else 'Pasek informacji: wybierz źródła w „Info ▾”'

    def scroll(self):
        if self.closed:
            return
        try:
            if self.winfo_ismapped():
                from ui_theme import palette
                colors = palette()
                self.canvas.configure(background=colors['bg'])
                text = self.compose()
                if self.canvas.itemcget(self.text, 'text') != text:
                    self.canvas.itemconfigure(self.text, text=text)
                self.canvas.itemconfigure(self.text, fill=colors['muted'])
                width = self.canvas.winfo_width()
                left, _, right, _ = self.canvas.bbox(self.text) or (0, 0, 0, 0)
                length = right - left
                if not self.hover:
                    self.offset -= SPEEDS.get(self.speed.get(), 1.5)
                if self.offset < -length:
                    self.offset = width
                self.canvas.coords(self.text, self.offset, 11)
            self.after(33, self.scroll)
        except tk.TclError:
            pass
