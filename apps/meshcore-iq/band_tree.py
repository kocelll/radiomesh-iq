"""Left panel of the Radio window: "Pasma" (groups -> bands -> segments, spots, mesh networks)
and "Stacje" (station catalogue by category, with search).

Picking a row calls on_pick(dict(hz, mode, low, high, label)). The tree follows the tuned
frequency (follow(hz)) without moving the user's scroll position more than needed.
"""
import tkinter as tk
from tkinter import ttk

import bandplan


CATEGORIES = (
    ('Przemienniki', ('Przemienniki 2 m', 'Przemienniki 70 cm', 'Przemienniki inne')),
    ('Radiofonia', ('Radio UKF', 'Radio AM')),
    ('Cyfrowe krótkofalarskie', ('FT8', 'FT4', 'JS8', 'WSPR', 'RTTY', 'PSK31', 'Olivia', 'MFSK16', 'SSTV')),
    ('CW', ('CW', 'CW QRP')),
    ('Fonia', ('SSB QRP', 'FM')),
    ('Lotnictwo i służby', ('Aircraft', 'Ratownictwo')),
    ('Morze i kolej', ('Morskie VHF', 'Kolej')),
    ('PMR i CB', ('PMR446', 'CB')),
    ('Satelity i pogoda', ('Satelity', 'Faks pogodowy')),
    ('Beacony i stacje czasu', ('Radiolatarnie', 'Stacje czasu')),
)
LOCATED = {'Przemienniki 2 m', 'Przemienniki 70 cm', 'Przemienniki inne', 'Radio UKF'}
GROUP_NAMES = {'Aircraft': 'Lotnicze'}


def category(group):
    return next((name for name, groups in CATEGORIES if group in groups), 'Inne')


class BandTree(ttk.Frame):
    def __init__(self, parent, on_pick, width=270, on_station=None, stations=()):
        super().__init__(parent, padding=(0, 0, 6, 0))
        self.on_pick = on_pick
        self.on_station = on_station
        self.stations = list(stations)
        self.rows = {}
        self.station_rows = {}
        top = ttk.Frame(self)
        top.pack(fill='x')
        self.view = tk.StringVar(value='Pasma')
        self.view_buttons = {}
        for name in ('Pasma', 'Stacje'):
            button = ttk.Button(top, text=name, width=8, command=lambda name=name: (self.view.set(name), self.switch()))
            button.pack(side='left')
            self.view_buttons[name] = button
        self.view_buttons['Pasma'].configure(style='Accent.TButton')
        ttk.Button(top, text='Zwiń', width=5, command=self.collapse).pack(side='right')
        self.station_panel = ttk.Frame(self)
        self.query = tk.StringVar()
        search = ttk.Frame(self.station_panel)
        search.pack(fill='x', pady=(4, 2))
        ttk.Label(search, text='Szukaj:').pack(side='left')
        entry = ttk.Entry(search, textvariable=self.query)
        entry.pack(side='left', fill='x', expand=True, padx=4)
        ttk.Button(search, text='×', width=2, command=lambda: self.query.set('')).pack(side='left')
        self.found = tk.StringVar()
        ttk.Label(self.station_panel, textvariable=self.found, style='MainMuted.TLabel').pack(anchor='w')
        # r31: "Moja lokalizacja" sorts repeaters and FM transmitters by distance and limits spectrum labels.
        place = ttk.Frame(self.station_panel)
        place.pack(fill='x', pady=(0, 2))
        self.place_text = tk.StringVar()
        ttk.Button(place, text='Lokalizacja…', command=self.ask_home).pack(side='left')
        ttk.Button(place, text='Odśwież przemienniki', command=self.refresh_repeaters).pack(side='left', padx=(4, 0))
        ttk.Label(self.station_panel, textvariable=self.place_text, style='MainMuted.TLabel',
                  wraplength=width).pack(anchor='w')
        self.on_home = None
        self.show_place()
        self.catalog = ttk.Treeview(self.station_panel, show='tree', selectmode='browse', height=22)
        self.catalog.column('#0', width=width, minwidth=width, stretch=True)
        cscroll = ttk.Scrollbar(self.station_panel, command=self.catalog.yview)
        self.catalog.configure(yscrollcommand=cscroll.set)
        cscroll.pack(side='right', fill='y')
        self.catalog.pack(side='left', fill='both', expand=True)
        self.catalog.bind('<<TreeviewSelect>>', self.station_picked)
        self.query.trace_add('write', lambda *_: self.fill_catalog())
        self.fill_catalog()
        self.band_panel = ttk.Frame(self)
        self.band_panel.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(self.band_panel, show='tree', selectmode='browse')
        self.tree.column('#0', width=width, minwidth=width, stretch=True)
        self.tree.configure(height=24)
        scroll = ttk.Scrollbar(self.band_panel, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.tree.pack(side='left', fill='both', expand=True)
        self.note = tk.StringVar()
        self.build()
        self.tree.bind('<<TreeviewSelect>>', self.picked)
        self.following = False

    def add(self, parent, text, row=None, open=False):
        item = self.tree.insert(parent, 'end', text=text, open=open)
        if row is not None:
            self.rows[item] = row
        return item

    def build(self):
        ham = self.add('', 'Krótkofalarskie', open=True)
        mesh = self.add('', 'Sieci mesh i APRS (dekodowanie)', open=True)
        for row in bandplan.MESH:
            self.add(mesh, row['name'], dict(hz=row['hz'], mode='NFM', low=row['hz'], high=row['hz'] + 1,
                                             label=row['name'], band=None, mesh=row['mesh']))
        for band in bandplan.HAM:
            node = self.add(ham, band['name'], dict(hz=self.band_start(band), mode=None, low=band['low'],
                                                     high=band['high'], label=band['name'], band=band['name']))
            for segment in band['segments']:
                hz, mode = bandplan.segment_target(band, segment)
                label = f"{bandplan.KIND_LABELS[segment['kind']]}  {segment['low']/1e6:.3f}–{segment['high']/1e6:.3f}"
                self.add(node, label, dict(hz=hz, mode=mode, low=segment['low'], high=segment['high'],
                                           label=f"{band['name']} · {bandplan.KIND_LABELS[segment['kind']]}",
                                           note=segment['note'], band=band['name']))
            if band['spots']:
                spots = self.add(node, 'Częstotliwości aktywności')
                for spot in band['spots']:
                    self.add(spots, f"{spot['name']}  {spot['hz']/1e6:.4f}",
                             dict(hz=spot['hz'], mode=spot['mode'], low=band['low'], high=band['high'],
                                  label=f"{band['name']} · {spot['name']}", band=band['name']))
        for group, rows in bandplan.OTHER.items():
            node = self.add('', group)
            for row in rows:
                hz = row.get('dial', (row['low'] + row['high']) // 2 if row['kind'] != 'am' else row['low'] + 50000)
                self.add(node, row['name'], dict(hz=int(hz), mode=bandplan.MODE_OF_KIND[row['kind']], low=row['low'],
                                                 high=row['high'], label=row['name'], band=row['name']))
            if group == 'Radiofonia':
                self.dab_node = self.add(node, 'DAB+ (radio cyfrowe)')
                self.fill_dab()

    def drop(self, item):
        for child in self.tree.get_children(item):
            self.drop(child)
        self.rows.pop(item, None)
        self.tree.delete(item)

    def fill_dab(self):
        """DAB+ (UX53-r35): scan, multiplexes found earlier, every Band III block."""
        import dab
        node = self.dab_node
        for item in self.tree.get_children(node):
            self.drop(item)
        def row(block, label):
            hz = dab.block_hz(block)
            return dict(hz=hz, mode='DAB', low=hz - 768000, high=hz + 768000, label=label, band=None, dab=block)
        self.add(node, 'Skanuj wszystkie bloki (5A–13F)', dict(row('5A', 'DAB+ · skan pasma III'), dab='scan', low=0, high=0))
        order = list(dab.BLOCKS)
        for block, info in sorted(dab.found().items(), key=lambda item: order.index(item[0])):
            name = info.get('label') or 'multipleks'
            self.add(node, f"{block} · {name} ({info.get('services', 0)})", row(block, f'DAB+ {block} · {name}'))
        every = self.add(node, 'Wszystkie bloki')
        for block in order:
            self.add(every, f'{block} · {dab.BLOCKS[block] / 1000:.3f} MHz', row(block, f'DAB+ {block}'))

    def refresh_dab(self):
        if getattr(self, 'dab_node', None) and self.tree.exists(self.dab_node):
            self.fill_dab()
            self.tree.item(self.dab_node, open=True)

    @staticmethod
    def band_start(band):
        """A band row opens its phone segment (or the first one) — the usual place to listen."""
        segment = next((s for s in band['segments'] if s['kind'] == 'phone'), band['segments'][0])
        return bandplan.segment_target(band, segment)[0]

    def picked(self, event=None):
        if self.following:
            return
        item = next(iter(self.tree.selection()), None)
        row = self.rows.get(item)
        if row is None:                     # a group: open or close it
            if item and self.tree.get_children(item):
                self.tree.item(item, open=not self.tree.item(item, 'open'))
            return
        target = dict(row)
        if target['mode'] is None:          # a band row: its default segment
            band = bandplan.ham_band(target['hz'])
            if band:
                segment = next((s for s in band['segments'] if s['low'] <= target['hz'] < s['high']), None)
                if segment:
                    target['mode'] = bandplan.segment_target(band, segment)[1]
        self.on_pick(target)

    def switch(self):
        stations = self.view.get() == 'Stacje'
        for name, button in self.view_buttons.items():
            button.configure(style='Accent.TButton' if name == self.view.get() else 'TButton')
        (self.band_panel if stations else self.station_panel).pack_forget()
        (self.station_panel if stations else self.band_panel).pack(fill='both', expand=True)

    def show_place(self, extra=''):
        import station_data
        home = station_data.home()
        data = station_data.repeaters()
        where = f'{home[0]:.3f}, {home[1]:.3f} – najbliższe pierwsze' if home else 'nie ustawiona (odległości i podpisy w pobliżu wyłączone)'
        self.place_text.set(f'Lokalizacja: {where}. Przemienniki: przemienniki.eu i przemienniki.net '
                            f'({data.get("date") or "?"}), radio UKF: UKE.{extra}')

    def ask_home(self):
        from tkinter import simpledialog, messagebox
        import station_data
        value = simpledialog.askstring('Moja lokalizacja', 'Lokator QTH (np. KO02MD) albo szerokość, długość '
                                       '(np. 52.23, 21.01).\nPuste pole usuwa lokalizację.', parent=self)
        if value is None:
            return
        position = station_data.parse_position(value) if value.strip() else None
        if value.strip() and position is None:
            messagebox.showerror('Moja lokalizacja', 'Nie rozpoznano lokatora ani współrzędnych.', parent=self)
            return
        station_data.set_home(position)
        self.show_place()
        self.fill_catalog()
        if self.on_home:
            self.on_home()

    def refresh_repeaters(self):
        import threading
        import station_data
        self.show_place(' Pobieram listę przemienników…')

        def run():
            try:
                count = station_data.refresh_repeaters()
                message = f' Odświeżono: {count} przemienników.'
            except Exception as error:
                message = f' Nie udało się odświeżyć ({error}).'
            self.after(0, lambda: self.repeaters_refreshed(message))
        threading.Thread(target=run, daemon=True).start()

    def repeaters_refreshed(self, message):
        import hf_catalog
        rows = hf_catalog.reload()
        low = min((r['frequency'] for r in self.stations), default=0)
        high = max((r['frequency'] for r in self.stations), default=10 ** 10)
        self.stations = [r for r in rows if low <= r['frequency'] <= high]
        self.show_place(message)
        self.fill_catalog()
        if self.on_home:
            self.on_home()

    def fill_catalog(self):
        import station_data
        home = station_data.home()
        query = self.query.get().strip().casefold().replace(',', '.')
        self.catalog.delete(*self.catalog.get_children(''))
        self.station_rows = {}
        shown = 0
        nodes = {}
        for name, _ in (*CATEGORIES, ('Inne', ())):
            nodes[name] = self.catalog.insert('', 'end', text=name, open=bool(query))
        groups = {}
        ordered = self.stations
        if home:
            # Repeaters and FM transmitters nearest first; everything else keeps frequency order.
            def key(row):
                if row['group'] in LOCATED and row.get('lat') is not None:
                    return (0, station_data.distance_km(home, (row['lat'], row['lon'])))
                return (0, 10 ** 6)
            ordered = sorted(self.stations, key=key)
        for row in ordered:
            mhz = f"{row['frequency'] / 1e6:.4f}"
            text = ' '.join((row['name'], row['group'], row['mode'], mhz, str(row.get('settings', '')),
                             str(row.get('kind', '')) if row['group'] in LOCATED else '')).casefold()
            if query and query not in text:
                continue
            cat = category(row['group'])
            key = (cat, row['group'])
            if key not in groups:
                groups[key] = self.catalog.insert(nodes[cat], 'end', text=GROUP_NAMES.get(row['group'], row['group']), open=bool(query))
            far = ''
            if home and row['group'] in LOCATED and row.get('lat') is not None:
                far = f"{station_data.distance_km(home, (row['lat'], row['lon'])):.0f} km  "
            item = self.catalog.insert(groups[key], 'end', text=f"{far}{mhz}  {row['name']} · {row['mode']}")
            self.station_rows[item] = row
            shown += 1
        # Subgroups in the fixed order of CATEGORIES (distance sorting must not reorder them).
        for (cat, group), item in groups.items():
            names = dict(CATEGORIES).get(cat, ())
            if group in names:
                self.catalog.move(item, nodes[cat], sum(1 for (c, g) in groups if c == cat and g in names
                                                       and names.index(g) < names.index(group)))
        for name, node in nodes.items():
            count = sum(len(self.catalog.get_children(g)) for g in self.catalog.get_children(node))
            if count:
                self.catalog.item(node, text=f'{name} ({count})')
            else:
                self.catalog.delete(node)
        self.found.set(f'{shown} stacji i częstotliwości' + (' pasuje' if query else ''))

    def station_picked(self, event=None):
        item = next(iter(self.catalog.selection()), None)
        row = self.station_rows.get(item)
        if row is None:
            if item and self.catalog.get_children(item):
                self.catalog.item(item, open=not self.catalog.item(item, 'open'))
            return
        if self.on_station:
            self.on_station(row)

    def collapse(self):
        if self.view.get() == 'Stacje':
            for item in self.catalog.get_children(''):
                self.catalog.item(item, open=False)
            return
        for item in self.tree.get_children(''):
            for child in self.tree.get_children(item):
                self.tree.item(child, open=False)

    def follow(self, hz):
        """Highlight the band/segment under hz (no tuning)."""
        best = None
        for item, row in self.rows.items():
            if row['low'] <= hz < row['high'] and row.get('mode') is not None and self.tree.parent(item) != '':
                span = row['high'] - row['low']
                if best is None or span < best[0]:
                    best = (span, item)
        if not best:
            return
        item = best[1]
        if self.tree.selection() == (item,):
            return
        self.following = True
        try:
            parent = self.tree.parent(item)
            while parent:
                self.tree.item(parent, open=True)
                parent = self.tree.parent(parent)
            self.tree.selection_set(item)
            self.tree.see(item)
        finally:
            self.after_idle(lambda: setattr(self, 'following', False))
