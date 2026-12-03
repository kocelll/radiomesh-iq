"""Radio FM · DAB+ (UX53-r40): a view of its own for listening to broadcast radio.

One list of FM and DAB+ stations (favourites on top), a "now playing" card with RDS or
DLS text, the DAB+ slide and the signal, and ◀◀ ▶/■ ▶▶ buttons.

FM is played by the Radio view's receiver (WFM with RDS), DAB+ by welle-cli (dab.Session).
The main window passes an `engine` with the few things only it can do:

    engine.play_fm(row)        tune the Radio view to an FM station and listen
    engine.stop_fm()           stop that reception
    engine.fm_state()          None, or dict(playing=bool, hz=…, rds_name=…, rds_text=…, level=…)
    engine.free_tuner(then)    stop whatever holds the tuner, then call then()
    engine.receiver()          dict(gain, ppm, index, device) for welle-cli / audio output
    engine.set_volume(value)   0–100, also for the Radio view (FM)
"""
import io
import json
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

import dab
import station_data

FAV_KEY, LAST_KEY, VOLUME_KEY = 'broadcast_favorites', 'broadcast_last', 'broadcast_volume'
FM_RANGE_KM = 100            # FM transmitters listed around the home position


# -- preferences ---------------------------------------------------------------
def _load():
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(**values):
    import preferences
    try:
        target = preferences.path()
        data = _load()
        data.update(values)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.broadcast.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


# -- stations ------------------------------------------------------------------
def fm_key(hz, program):
    return f'fm:{int(hz)}:{program}'


def dab_key(block, sid):
    return f'dab:{block}:{sid}'


def fm_list(position=None, limit_km=FM_RANGE_KM):
    """FM programmes: one row per (programme, frequency), nearest transmitter, sorted by distance
    (or by frequency without a home position)."""
    best = {}
    for item in station_data.fm_stations().get('items', []):
        distance = station_data.distance_km(position, (item.get('lat'), item.get('lon'))) if position else None
        if position and (distance is None or distance > limit_km):
            continue
        key = fm_key(item['hz'], item['program'])
        if key not in best or (distance is not None and distance < (best[key]['km'] if best[key]['km'] is not None else 1e9)):
            best[key] = dict(key=key, kind='fm', hz=int(item['hz']), label=item['program'], place=item.get('place', ''),
                             km=distance, lat=item.get('lat'), lon=item.get('lon'))
    rows = list(best.values())
    rows.sort(key=lambda r: (r['km'] if r['km'] is not None else 0, r['hz']) if position else (r['hz'], r['label']))
    return rows


def mux_key(block, mux=''):
    return f'mux:{block}:{mux}'


def mux_list(position=None, limit_km=FM_RANGE_KM):
    """DAB+ multiplexes (UX53-r42): transmitters from the UKE permit list near the home position
    (nearest transmitter per block, sorted by distance), plus blocks found by a scan. Each has
    'stations' — the names remembered after tuning or scanning that block."""
    best = {}
    for t in station_data.dab_transmitters().get('items', []):
        km = station_data.distance_km(position, (t['lat'], t['lon'])) if position else None
        if position and (km is None or km > limit_km):
            continue
        # with a position one multiplex per block (the nearest); without, every multiplex once
        group = t['block'] if position else (t['block'], t['mux'])
        old = best.get(group)
        if old is None or (km is not None and km < (old['km'] if old['km'] is not None else 1e9)):
            best[group] = dict(key=mux_key(t['block'], t['mux']), kind='mux', block=t['block'], mux=t['mux'],
                               label=f"{t['mux']} · {t['block']}", place=t['name'], km=km, erp=t['erp'])
    blocks = {row['block'] for row in best.values()}
    for block, info in dab.found().items():
        if block not in blocks:
            name = info.get('label') or 'multipleks'
            best[block] = dict(key=mux_key(block, name), kind='mux', block=block, mux=name,
                               label=f'{name} · {block}', place='znaleziony skanem', km=None, erp=None)
    rows = list(best.values())
    rows.sort(key=lambda r: (r['km'] is None, r['km'] or 0, r['mux'], r['block']))
    for row in rows:
        known = dab.found().get(row['block']) or {}
        row['stations'] = [dict(key=dab_key(row['block'], s['sid']), kind='dab', block=row['block'], sid=s['sid'],
                                label=s['label'], mux=known.get('label') or row['mux'])
                           for s in dab.stations(row['block'])]
    return rows


def dab_list(position=None):
    """All DAB+ stations under the listed multiplexes (flat)."""
    return [s for m in mux_list(position) for s in m['stations']]


def where(row):
    if row['kind'] == 'fm':
        return f"FM {row['hz'] / 1e6:.1f} MHz".replace('.', ',')
    return f"DAB+ {row['block']}"


def detail(row):
    if row['kind'] in ('fm', 'mux'):
        km = f" · {row['km']:.0f} km" if row.get('km') is not None else ''
        return f"{row.get('place', '')}{km}"
    return row.get('mux', '')


def matches(row, query):
    if not query:
        return True
    import home_dialog
    text = home_dialog.fold(' '.join(str(row.get(k) or '') for k in ('label', 'place', 'mux', 'block')))
    return all(part in text for part in home_dialog.fold(query).split())


def fm_row_for_radio(row):
    """The row the Radio view's station list uses (station_data.fm_rows)."""
    return dict(frequency=row['hz'], group='Radio UKF', name=f"{row['label']} · {row.get('place', '')}", mode='WFM',
                settings='Szerokie FM · filtr 160 kHz', kind='', source='UKE', url=station_data.UKE_FM,
                step='100 kHz', lat=row.get('lat'), lon=row.get('lon'))


# -- the view ------------------------------------------------------------------
class View(ttk.Frame):
    def __init__(self, parent, engine):
        super().__init__(parent, padding=(0, 8, 0, 0))
        self.engine = engine
        self.rows = {}               # tree iid -> station row
        self.current = None          # station row being played (or tuned)
        self.current_iid = None
        self.session = None          # dab.Session
        self.pending_sid = None      # DAB+ station to play once the multiplex is known
        self.scanning = False
        self.scan_stop = threading.Event()
        self.events = queue.Queue()
        self.photo = None
        self.slide_time = None
        self.closed = False
        data = _load()
        self.favorites = [f for f in data.get(FAV_KEY) or [] if isinstance(f, dict) and f.get('key')]
        self.volume = tk.DoubleVar(value=min(100, max(0, float(data.get(VOLUME_KEY, 60) or 0))))
        self.status = tk.StringVar(value='')
        self.name = tk.StringVar(value='Wybierz stację z listy')
        self.subtitle = tk.StringVar(value='')
        self.text = tk.StringVar(value='')
        self.signal = tk.StringVar(value='')
        self.place = tk.StringVar(value='')
        self.query = tk.StringVar(value='')
        self.muxes = []
        self.build()
        self.fill()
        self.query.trace_add('write', lambda *a: self.after_idle(self.fill))
        self.volume.trace_add('write', lambda *a: self.volume_changed())
        self.after(400, self.tick)

    # -- layout ---------------------------------------------------------------
    def build(self):
        body = ttk.Frame(self); body.pack(fill='both', expand=True)
        left = ttk.LabelFrame(body, text='Stacje', padding=6)
        left.pack(side='left', fill='both', expand=True)
        right = ttk.LabelFrame(body, text='Teraz gra', padding=10)
        right.pack(side='left', fill='both', expand=True, padx=(8, 0))
        self.left, self.right = left, right

        # Buttons on top (UX53-r41): under a tall list they were out of sight.
        top = ttk.Frame(left); top.pack(fill='x', pady=(0, 4))
        self.scan_button = ttk.Button(top, text='Skanuj DAB+', command=self.scan)
        self.scan_button.pack(side='left')
        ttk.Button(top, text='Odtwórz', command=self.play_selected).pack(side='left', padx=6)
        ttk.Button(top, text='Lokalizacja…', command=self.ask_home).pack(side='left')
        ttk.Label(top, textvariable=self.status, style='MainMuted.TLabel').pack(side='left', padx=(8, 0))
        ttk.Label(left, textvariable=self.place, style='MainMuted.TLabel').pack(fill='x', pady=(0, 4))
        search = ttk.Frame(left); search.pack(fill='x', pady=(0, 4))
        ttk.Label(search, text='Szukaj:').pack(side='left')
        ttk.Entry(search, textvariable=self.query).pack(side='left', fill='x', expand=True, padx=4)
        ttk.Button(search, text='×', width=2, command=lambda: self.query.set('')).pack(side='left')
        table = ttk.Frame(left); table.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(table, columns=('where', 'detail'), show='tree headings', selectmode='browse', height=16)
        self.tree.heading('#0', text='Stacja', anchor='w')
        self.tree.heading('where', text='Pasmo', anchor='w')
        self.tree.heading('detail', text='Nadajnik / multipleks', anchor='w')
        self.tree.column('#0', width=230, stretch=True)
        self.tree.column('where', width=110, stretch=False)
        self.tree.column('detail', width=190, stretch=True)
        scroll = ttk.Scrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.tree.pack(side='left', fill='both', expand=True)
        self.tree.bind('<Double-1>', lambda e: self.play_selected())
        self.tree.bind('<Return>', lambda e: self.play_selected())
        self.tree.tag_configure('playing', foreground='#e0a030')

        ttk.Label(right, textvariable=self.name, style='Title.TLabel').pack(anchor='w')
        ttk.Label(right, textvariable=self.subtitle, style='MainMuted.TLabel').pack(anchor='w', pady=(2, 8))
        middle = ttk.Frame(right); middle.pack(fill='x')
        self.slide = ttk.Label(middle)
        self.slide.pack(side='left', padx=(0, 10))
        self.text_label = ttk.Label(middle, textvariable=self.text, wraplength=360, justify='left')
        self.text_label.pack(side='left', fill='x', expand=True, anchor='n')
        middle.bind('<Configure>', lambda e: self.text_label.configure(wraplength=max(200, e.width - (250 if self.photo else 10))))
        ttk.Label(right, textvariable=self.signal, style='MainMuted.TLabel').pack(anchor='w', pady=(8, 10))
        controls = ttk.Frame(right); controls.pack(anchor='w')
        self.prev_button = ttk.Button(controls, text='◀◀', width=4, command=lambda: self.step(-1))
        self.play_button = ttk.Button(controls, text='▶', width=4, command=self.toggle)
        self.next_button = ttk.Button(controls, text='▶▶', width=4, command=lambda: self.step(1))
        self.fav_button = ttk.Button(controls, text='☆ Ulubiona', command=self.toggle_favorite)
        for widget in (self.prev_button, self.play_button, self.next_button):
            widget.pack(side='left', padx=(0, 4))
        self.fav_button.pack(side='left', padx=(10, 0))
        volume = ttk.Frame(right); volume.pack(anchor='w', pady=(10, 0))
        ttk.Label(volume, text='Głośność').pack(side='left')
        ttk.Scale(volume, from_=0, to=100, variable=self.volume, length=160).pack(side='left', padx=6)
        self.sync_buttons()

    # -- list -----------------------------------------------------------------
    def fill(self):
        selected = self.current['key'] if self.current else None
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        position = station_data.home()
        query = self.query.get().strip()
        fm = [r for r in fm_list(position) if matches(r, query)]
        muxes = []
        for m in mux_list(position):
            stations = [s for s in m['stations'] if matches(s, query)]
            if stations or matches(m, query):
                muxes.append(dict(m, stations=stations if query and not matches(m, query) else m['stations']))
        self.muxes = muxes
        favorites = [r for r in self.favorites if matches(r, query)]
        fav_node = self.tree.insert('', 'end', iid='fav', text=f'★ Ulubione ({len(favorites)})', open=True)
        fm_node = self.tree.insert('', 'end', iid='fm', text=f'FM ({len(fm)})', open=bool(position or query))
        count = sum(len(m['stations']) for m in muxes)
        dab_node = self.tree.insert('', 'end', iid='dab', text=f'DAB+ ({len(muxes)} multipleksów, {count} stacji)', open=True)
        for node, rows in ((fav_node, favorites), (fm_node, fm)):
            for row in rows:
                iid = f'{node}|{row["key"]}'
                self.tree.insert(node, 'end', iid=iid, text=row['label'], values=(where(row), detail(row)))
                self.rows[iid] = row
        playing_block = self.current.get('block') if self.current else None
        for m in muxes:
            node = f'dab|{m["key"]}'
            self.tree.insert(dab_node, 'end', iid=node, text=m['label'], values=(where(m), detail(m)),
                             open=bool(query) or m['block'] == playing_block or len(muxes) <= 3)
            self.rows[node] = m
            for s in m['stations']:
                iid = f'{node}|{s["key"]}'
                self.tree.insert(node, 'end', iid=iid, text=s['label'], values=(where(s), s.get('mux', '')))
                self.rows[iid] = s
            if not m['stations']:
                self.tree.insert(node, 'end', iid=f'{node}|hint', text='Dwuklik na multipleksie: stacje pojawią się po dostrojeniu',
                                 values=('', ''))
        if not favorites:
            self.tree.insert(fav_node, 'end', iid='fav|hint', text='Dodaj: ☆ Ulubiona' if not query else 'brak', values=('', ''))
        if not muxes:
            self.tree.insert(dab_node, 'end', iid='dab|hint', text='brak' if query else 'Naciśnij „Skanuj DAB+”', values=('', ''))
        import home_dialog
        self.place.set(f'FM i DAB+ w promieniu {FM_RANGE_KM} km od: {home_dialog.describe()}' if position
                       else 'Lokalizacja nie ustawiona: listy bez odległości (kliknij „Lokalizacja…” i wpisz miejscowość).')
        if selected:
            self.mark(selected)
        self.status.set(f'FM: {len(fm)} · DAB+: {len(muxes)} mux / {count} stacji · ulubione: {len(favorites)}')

    def ask_home(self):
        """Same dialog as Radio → Stacje: place name, QTH locator or coordinates."""
        import home_dialog
        return home_dialog.ask(self, lambda position: self.fill())

    def mark(self, key):
        for iid, row in self.rows.items():
            self.tree.item(iid, tags=('playing',) if row['key'] == key else ())

    def play_selected(self):
        iid = next(iter(self.tree.selection()), None)
        if iid in self.rows:
            self.play(self.rows[iid], iid)
        elif iid and self.tree.get_children(iid):
            self.tree.item(iid, open=not self.tree.item(iid, 'open'))

    def step(self, direction):
        """◀◀ / ▶▶: previous / next station in the same group as the current one."""
        if not self.rows:
            return
        iid = self.current_iid if self.current_iid in self.rows else next(iter(self.tree.selection()), None)
        if iid not in self.rows:
            group = 'fav' if self.favorites else 'fm' if self.tree.get_children('fm') else 'dab'
            items = [i for i in self.tree.get_children(group) if i in self.rows]
            if items:
                self.play(self.rows[items[0]], items[0])
            return
        siblings = [i for i in self.tree.get_children(self.tree.parent(iid)) if i in self.rows]
        target = siblings[(siblings.index(iid) + direction) % len(siblings)]
        self.tree.selection_set(target); self.tree.see(target)
        self.play(self.rows[target], target)

    # -- playing --------------------------------------------------------------
    def play(self, row, iid=None):
        self.current, self.current_iid = row, iid
        self.mark(row['key'])
        self.name.set(row['label'])
        self.text.set(''); self.signal.set('Łączę…'); self.started = time.monotonic()
        self.clear_slide()
        _save(**{LAST_KEY: row})
        if row['kind'] == 'fm':
            self.subtitle.set(' · '.join(x for x in (where(row), detail(row)) if x))
            self.close_session()
            self.engine.set_volume(self.volume.get())
            self.engine.play_fm(fm_row_for_radio(row))
        elif row['kind'] == 'mux':
            # A multiplex: tune its block; the last (or first) station plays when the list arrives.
            self.subtitle.set(f"{where(row)} · {detail(row)} · {dab.BLOCKS[row['block']] / 1000:.3f} MHz".replace('.', ','))
            self.text.set('Pobieram listę stacji multipleksu…')
            if self.session and self.session.block == row['block'] and self.session.alive() and self.session.mux:
                self.pending_sid = '*'
                self.event('mux', self.session.mux)
            else:
                self.pending_sid = '*'
                self.engine.free_tuner(lambda: self.open_block(row['block']))
        else:
            self.subtitle.set(f"{where(row)} · {row.get('mux', '')} · {dab.BLOCKS[row['block']] / 1000:.3f} MHz".replace('.', ','))
            if self.session and self.session.block == row['block'] and self.session.alive():
                self.pending_sid = None
                self.session.play(row['sid'])
                dab.save_last(row['block'], row['sid'])
            else:
                self.pending_sid = row['sid']
                self.engine.free_tuner(lambda: self.open_block(row['block']))
        self.sync_buttons()

    def open_block(self, block):
        if self.closed:
            return
        self.close_session()
        settings = self.engine.receiver()
        try:
            self.session = dab.Session(block, gain=settings.get('gain'), ppm=settings.get('ppm', 0), index=settings.get('index', 0),
                                       on_mux=lambda m: self.events.put(('mux', m)),
                                       on_error=lambda e: self.events.put(('error', e))).start()
        except Exception as error:
            self.session = None
            self.signal.set(str(error))
            self.sync_buttons()
            return
        self.session.volume = self.volume.get() / 100
        self.session.device = settings.get('device')
        self.signal.set('Szukam multipleksu (kilka sekund)…')
        self.sync_buttons()

    def close_session(self):
        session, self.session = self.session, None
        if session:
            session.stop()

    def playing(self):
        if self.current is None:
            return False
        if self.current['kind'] in ('dab', 'mux'):
            return self.session is not None
        state = self.engine.fm_state()
        return bool(state and state.get('playing') and round(state.get('hz') or 0) == self.current['hz'])

    def toggle(self):
        if self.playing():
            self.stop()
        elif self.current:
            self.play(self.current, self.current_iid)
        elif next(iter(self.tree.selection()), None) in self.rows:
            self.play_selected()
        else:
            self.step(1)

    def stop(self):
        """Stop this view's reception (also used by the main window to free the tuner)."""
        self.pending_sid = None
        self.stop_scan()
        self.close_session()
        if self.current and self.current['kind'] == 'fm':
            state = self.engine.fm_state()
            if state and state.get('playing'):
                self.engine.stop_fm()
        self.text.set('')
        self.signal.set('Zatrzymano.')
        self.sync_buttons()

    def release(self):
        """The main window takes the tuner for another view: stop DAB+ (FM belongs to Radio)."""
        self.pending_sid = None
        self.stop_scan()
        self.close_session()
        self.sync_buttons()

    def volume_changed(self):
        value = self.volume.get()
        if self.session:
            self.session.volume = value / 100
        self.engine.set_volume(value)
        try:
            self.after_cancel(self._volume_timer)
        except (AttributeError, tk.TclError, ValueError):
            pass
        self._volume_timer = self.after(600, lambda: _save(**{VOLUME_KEY: round(self.volume.get())}))

    # -- favourites -------------------------------------------------------------
    def is_favorite(self, row):
        return any(f['key'] == row['key'] for f in self.favorites)

    def toggle_favorite(self):
        row = self.current
        if row is None:
            iid = next(iter(self.tree.selection()), None)
            row = self.rows.get(iid)
        if row is None:
            return
        if self.is_favorite(row):
            self.favorites = [f for f in self.favorites if f['key'] != row['key']]
        else:
            self.favorites.append(dict(row))
        _save(**{FAV_KEY: self.favorites})
        self.fill()
        if self.current:
            # ◀◀ ▶▶ stay in the group the station was played from, if it is still there
            group = (self.current_iid or 'fm|').split('|')[0]
            places = [iid for iid, r in self.rows.items() if r['key'] == self.current['key']]
            same = [iid for iid in places if iid.startswith(group + '|')]
            self.current_iid = (same or places or [None])[0]
        self.sync_buttons()

    def sync_buttons(self):
        on = self.playing()
        try:
            # lit while playing, like Start in the other views
            self.play_button.configure(text='■' if on else '▶', style='Accent.TButton' if on else 'TButton')
            fav = self.current is not None and self.is_favorite(self.current)
            self.fav_button.configure(text='★ Ulubiona' if fav else '☆ Ulubiona',
                                      style='Accent.TButton' if fav else 'TButton')
        except tk.TclError:
            pass

    # -- DAB+ scan ----------------------------------------------------------------
    def scan(self):
        if self.scanning:
            self.stop_scan()
            return
        self.pending_sid = None
        self.engine.free_tuner(self._scan)

    def _scan(self):
        if self.closed:
            return
        self.close_session()
        self.scanning = True
        self.scan_stop = threading.Event()
        self.scan_button.configure(text='Przerwij skan')
        # With a home position only the blocks of nearby multiplexes (much faster than all 38).
        position = station_data.home()
        near = [m['block'] for m in mux_list(position)] if position else []
        blocks = [b for b in dab.BLOCKS if b in near] or list(dab.BLOCKS)
        self.status.set(f'Skan DAB+: {len(blocks)} bloków ({", ".join(blocks) if len(blocks) <= 8 else "całe pasmo III"}), ok. 8 s na blok…')
        settings = self.engine.receiver()
        stop = self.scan_stop

        def run():
            try:
                dab.scan(blocks, lambda b, label, rows: self.events.put(('scanned', (b, label, rows))), stop,
                         gain=settings.get('gain'), ppm=settings.get('ppm', 0), index=settings.get('index', 0))
                self.events.put(('scan-done', None))
            except Exception as error:
                self.events.put(('scan-done', str(error)))
        threading.Thread(target=run, daemon=True).start()

    def stop_scan(self):
        if self.scanning:
            self.scan_stop.set()

    def active(self):
        """Holds the tuner (for the main window's tuner arbitration)."""
        return self.session is not None or self.scanning

    # -- slide ---------------------------------------------------------------------
    def clear_slide(self):
        self.photo = None
        self.slide_time = None
        try:
            self.slide.configure(image='')
        except tk.TclError:
            pass

    def show_slide(self, key, data):
        if not data or not self.current or self.current['key'] != key:
            return
        try:
            from PIL import Image, ImageTk
            image = Image.open(io.BytesIO(data))
            image.thumbnail((240, 180))
            self.photo = ImageTk.PhotoImage(image)
            self.slide.configure(image=self.photo)
        except Exception:
            pass

    # -- periodic --------------------------------------------------------------------
    def tick(self):
        if self.closed:
            return
        try:
            while True:
                kind, value = self.events.get_nowait()
                self.event(kind, value)
        except queue.Empty:
            pass
        if self.current and self.current['kind'] == 'fm':
            state = self.engine.fm_state()
            if state and state.get('playing') and round(state.get('hz') or 0) == self.current['hz']:
                name, text = state.get('rds_name') or '', state.get('rds_text') or ''
                self.text.set('\n'.join(x for x in (f'RDS: {name}' if name else '', text) if x) or 'RDS: czekam na dane…')
                self.signal.set(state.get('level') or 'Odbiór FM')
            elif self.signal.get().startswith('Łączę'):
                if time.monotonic() - getattr(self, 'started', 0) > 12:
                    self.signal.set('FM nie gra: sprawdź odbiornik i status w widoku Radio.')
            elif not self.signal.get().startswith(('Zatrzymano', 'FM nie gra')):
                self.signal.set('Zatrzymano.')
                self.text.set('')
        self.sync_buttons()
        try:
            self.after(500, self.tick)
        except tk.TclError:
            pass

    def event(self, kind, value):
        if kind == 'mux' and self.session:
            info = dab.ensemble(value)
            rows = dab.services(value)
            block = self.session.block
            if rows:
                before = [s['sid'] for s in dab.stations(block)]
                dab.remember(block, info['label'], len(rows), rows)
                if [s['sid'] for s in dab.stations(block)] != before:
                    self.fill()                         # the multiplex now shows its stations
            if self.pending_sid == '*' and rows:
                # a multiplex was chosen: play the station heard last there, else the first one
                last = dab.last(block)
                pick = next((r for r in rows if r['sid'] == last), rows[0])
                station = dict(key=dab_key(block, pick['sid']), kind='dab', block=block, sid=pick['sid'],
                               label=pick['label'], mux=info['label'] or (self.current or {}).get('mux', ''))
                self.current = station
                self.current_iid = next((i for i, r in self.rows.items() if r['key'] == station['key'] and i.startswith('dab|')), None)
                self.name.set(station['label']); self.text.set('')
                self.mark(station['key'])
                self.pending_sid = pick['sid']
                _save(**{LAST_KEY: station})
            if self.pending_sid and any(r['sid'] == self.pending_sid for r in rows):
                sid, self.pending_sid = self.pending_sid, None
                self.session.volume = self.volume.get() / 100
                self.session.play(sid)
                dab.save_last(self.session.block, sid)
            current = self.current if self.current and self.current['kind'] == 'dab' else None
            row = next((r for r in rows if current and r['sid'] == current['sid']), None)
            self.signal.set(dab.quality(info, rows, current['sid'] if current else None)
                            or 'Brak synchronizacji — sprawdź antenę (pasmo III, pionowo).')
            if row:
                if row['dls'] != self.text.get():
                    self.text.set(row['dls'])
                if row['mot'] and row['mot'] != self.slide_time:
                    self.slide_time = row['mot']
                    session, sid, key = self.session, row['sid'], current['key']
                    threading.Thread(target=lambda: self.events.put(('slide', (key, session.slide(sid)))), daemon=True).start()
        elif kind == 'error':
            self.signal.set(value)
            if self.session and not self.session.alive():
                self.close_session()
        elif kind == 'slide':
            self.show_slide(*value)
        elif kind == 'scanned':
            block, label, rows = value
            self.status.set(f'Blok {block}: ' + (f'{label or "multipleks"} — stacji: {len(rows)}' if rows else 'pusto'))
        elif kind == 'scan-done':
            self.scanning = False
            self.scan_button.configure(text='Skanuj DAB+')
            self.fill()
            if value:
                self.status.set(value)
        self.sync_buttons()

    def destroy(self):
        self.closed = True
        self.stop_scan()
        self.close_session()
        super().destroy()
