"""Moja lokalizacja (UX53-r41): place name, QTH locator or coordinates.

A place name is looked up first in the names the program already has (cities of the offline
map, QTH of repeaters), then — only after "Szukaj" — in OpenStreetMap
Nominatim (one request, identified, results credited). No IP geolocation.
"""
import json
import os
import threading
import unicodedata
import urllib.parse
import urllib.request
import tkinter as tk
from tkinter import ttk

import station_data

NOMINATIM = 'https://nominatim.openstreetmap.org/search'
CREDIT = 'Wyszukiwanie miejscowości: © OpenStreetMap (Nominatim)'


def fold(text):
    text = unicodedata.normalize('NFKD', str(text or '').casefold().replace('ł', 'l'))
    return ''.join(c for c in text if not unicodedata.combining(c)).strip()


_places = None


def local_places():
    """[(name, detail, lat, lon)] known without internet."""
    global _places
    if _places is not None:
        return _places
    rows = []
    try:
        data = json.loads(open(station_data.bundled('map-offline-details.json'), encoding='utf-8').read())
        rows += [(c['name'], 'miasto (mapa offline)', c['lat'], c['lon']) for c in data.get('cities', [])
                 if 48.5 <= c['lat'] <= 55.5 and 13.5 <= c['lon'] <= 24.5]
    except (OSError, ValueError, KeyError):
        pass
    try:
        for r in station_data.repeaters().get('items', []):
            if r.get('qth') and r.get('lat') is not None:
                rows.append((r['qth'], 'QTH przemiennika', r['lat'], r['lon']))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    _places = rows
    return rows


def search_local(text):
    key = fold(text)
    if not key:
        return []
    seen, out = set(), []
    for name, detail, lat, lon in local_places():
        if fold(name) == key:
            tag = (fold(name), round(lat, 2), round(lon, 2))
            if tag not in seen:
                seen.add(tag); out.append(dict(name=name, detail=detail, lat=lat, lon=lon))
    return out[:5]


def search_online(text, timeout=8):
    """Nominatim: Poland first, then anywhere. [(name, detail, lat, lon)]."""
    url = os.environ.get('RADIOMESH_GEOCODE_URL') or NOMINATIM
    out = []
    for country in ('pl', None):
        query = dict(q=text, format='jsonv2', limit='8', addressdetails='0', **{'accept-language': 'pl'})
        if country:
            query['countrycodes'] = country
        request = urllib.request.Request(url + '?' + urllib.parse.urlencode(query),
                                         headers={'User-Agent': 'RadioMesh-IQ (https://github.com/kocelll/radiomesh-iq)'})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            items = json.loads(response.read(500000).decode('utf-8'))
        for item in items if isinstance(items, list) else []:
            try:
                name = str(item.get('name') or item['display_name'].split(',')[0])
                out.append(dict(name=name, detail=str(item.get('display_name', ''))[:120],
                                lat=float(item['lat']), lon=float(item['lon'])))
            except (KeyError, ValueError, TypeError):
                continue
        if out:
            break
    return out


def describe():
    home = station_data.home()
    if not home:
        return ''
    name = station_data.home_name()
    return name or f'{home[0]:.3f}, {home[1]:.3f}'


class Dialog(tk.Toplevel):
    """Type a place, locator or coordinates; pick one of the found places."""

    def __init__(self, parent, on_done=None):
        super().__init__(parent)
        self.title('Moja lokalizacja')
        self.transient(parent.winfo_toplevel())
        self.on_done = on_done
        self.results = []
        self.text = tk.StringVar(value=station_data.home_name() or '')
        self.status = tk.StringVar(value='Wpisz miejscowość (np. Piaseczno), lokator QTH (np. KO02MD) albo współrzędne (52.23, 21.01).')
        box = ttk.Frame(self, padding=12); box.pack(fill='both', expand=True)
        row = ttk.Frame(box); row.pack(fill='x')
        self.entry = ttk.Entry(row, textvariable=self.text, width=40)
        self.entry.pack(side='left', fill='x', expand=True)
        self.entry.bind('<Return>', lambda e: self.search())
        self.search_button = ttk.Button(row, text='Szukaj', command=self.search, style='Accent.TButton')
        self.search_button.pack(side='left', padx=(6, 0))
        ttk.Label(box, textvariable=self.status, wraplength=440, style='MainMuted.TLabel').pack(fill='x', pady=(8, 4))
        self.list = tk.Listbox(box, height=7, activestyle='dotbox')
        self.list.pack(fill='both', expand=True)
        self.list.bind('<Double-1>', lambda e: self.choose())
        self.list.bind('<Return>', lambda e: self.choose())
        buttons = ttk.Frame(box); buttons.pack(fill='x', pady=(8, 0))
        ttk.Button(buttons, text='Ustaw wybraną', command=self.choose).pack(side='left')
        ttk.Button(buttons, text='Usuń lokalizację', command=self.clear).pack(side='left', padx=6)
        ttk.Button(buttons, text='Anuluj', command=self.destroy).pack(side='right')
        self.credit = ttk.Label(box, text='', style='MainMuted.TLabel')
        self.credit.pack(anchor='w', pady=(6, 0))
        self.entry.focus_set()
        self.entry.select_range(0, 'end')

    def search(self):
        text = self.text.get().strip()
        if not text:
            return
        position = station_data.parse_position(text)
        if position:
            self.done(position, None)
            return
        self.show(search_local(text), local=True)
        self.status.set(f'Szukam „{text}” w OpenStreetMap…')
        self.search_button.state(['disabled'])
        box = []

        def work():
            try:
                box.append((search_online(text), None))
            except Exception as error:
                box.append(([], error))

        def poll():
            if not box:
                try:
                    self.after(150, poll)
                except tk.TclError:
                    pass
                return
            found, error = box[0]
            try:
                self.search_button.state(['!disabled'])
                if found:
                    self.credit.configure(text=CREDIT)
                known = {(round(r['lat'], 2), round(r['lon'], 2)) for r in self.results}
                self.show(self.results + [r for r in found if (round(r['lat'], 2), round(r['lon'], 2)) not in known])
                if error and not self.results:
                    self.status.set('Brak połączenia z OpenStreetMap. Wpisz lokator QTH albo współrzędne.')
                elif not self.results:
                    self.status.set(f'Nie znaleziono „{text}”. Spróbuj z nazwą powiatu albo województwa, np. „Wola, mazowieckie”.')
                else:
                    self.status.set('Wybierz miejscowość z listy i kliknij „Ustaw wybraną” (albo dwuklik).')
            except tk.TclError:
                pass
        threading.Thread(target=work, daemon=True).start()
        self.after(150, poll)

    def show(self, rows, local=False):
        self.results = list(rows)
        self.list.delete(0, 'end')
        for r in self.results:
            self.list.insert('end', f"{r['name']} — {r['detail']}" if r.get('detail') else r['name'])
        if self.results:
            self.list.selection_clear(0, 'end'); self.list.selection_set(0); self.list.activate(0)

    def choose(self):
        selection = self.list.curselection()
        if not selection:
            return
        r = self.results[selection[0]]
        self.done((round(r['lat'], 4), round(r['lon'], 4)), r['name'])

    def clear(self):
        self.done(None, None)

    def done(self, position, name):
        station_data.set_home(position, name=name)
        if self.on_done:
            self.on_done(position)
        self.destroy()


def ask(parent, on_done=None):
    return Dialog(parent, on_done)
