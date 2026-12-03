"""DAB+ panel of the Radio view (UX53-r35): stations, DLS text, slides, signal quality."""
import io
import queue
import threading
import tkinter as tk
from tkinter import ttk

import dab


class Panel(ttk.LabelFrame):
    """Owned by the Radio window; host gives receiver settings and audio output."""

    def __init__(self, parent, host):
        super().__init__(parent, text='DAB+', padding=6)
        self.host = host
        self.session = None
        self.block = None
        self.playing = None
        self.rows = []
        self.events = queue.Queue()
        self.scan_stop = threading.Event()
        self.scanning = False
        self.slide_time = None
        self.photo = None
        self.title = tk.StringVar(value='DAB+')
        self.quality = tk.StringVar(value='')
        self.station = tk.StringVar(value='')
        self.dls = tk.StringVar(value='')
        top = ttk.Frame(self); top.pack(fill='x')
        ttk.Label(top, textvariable=self.title, style='MainMuted.TLabel').pack(side='left')
        ttk.Button(top, text='Zatrzymaj DAB+', command=self.stop).pack(side='right')
        self.scan_button = ttk.Button(top, text='Skanuj wszystkie bloki', command=self.scan)
        self.scan_button.pack(side='right', padx=6)
        ttk.Label(self, textvariable=self.quality, style='MainMuted.TLabel').pack(anchor='w', pady=(2, 4))
        now = ttk.Frame(self); now.pack(fill='x', pady=(0, 6))          # "now playing": slide, name, DLS
        self.slide = ttk.Label(now)
        self.slide.pack(side='left', padx=(0, 10))
        text = ttk.Frame(now); text.pack(side='left', fill='x', expand=True, anchor='n')
        ttk.Label(text, textvariable=self.station, style='Title.TLabel').pack(anchor='w')
        self.dls_label = ttk.Label(text, textvariable=self.dls, wraplength=520, justify='left')
        self.dls_label.pack(anchor='w', pady=(2, 0), fill='x')
        text.bind('<Configure>', lambda e: self.dls_label.configure(wraplength=max(200, e.width - 8)))
        body = ttk.Frame(self); body.pack(fill='both', expand=True)
        columns = (('label', 'Stacja', 220), ('kind', 'Typ', 54), ('kbps', 'kb/s', 50), ('pty', 'Gatunek', 130))
        self.table = ttk.Treeview(body, columns=[c for c, _, _ in columns], show='headings', height=7, selectmode='browse')
        for key, title, width in columns:
            self.table.heading(key, text=title, anchor='w')
            self.table.column(key, width=width, stretch=key == 'label', anchor='w')
        scroll = ttk.Scrollbar(body, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.table.pack(side='left', fill='both', expand=True)
        self.table.bind('<<TreeviewSelect>>', self.picked)
        self.after(250, self.pump)

    # -- receiver ----------------------------------------------------------
    def settings(self):
        v = self.host.vars
        def num(key, default=0):
            try:
                return float(v[key].get())
            except (KeyError, ValueError, tk.TclError):
                return default
        return dict(gain=num('gain') or None, ppm=int(num('ppm')), index=int(num('index')))

    def open_block(self, block):
        self.stop_scan()
        self.close_session()
        self.block, self.rows, self.playing, self.slide_time = block, [], None, None
        self.table.delete(*self.table.get_children())
        self.station.set(''); self.dls.set(''); self.slide.configure(image=''); self.photo = None
        self.title.set(f'DAB+ · blok {block} · {dab.BLOCKS[block] / 1000:.3f} MHz · synchronizacja…')
        self.quality.set('Szukam multipleksu (kilka sekund)…')
        try:
            self.session = dab.Session(block, on_mux=lambda m: self.events.put(('mux', m)),
                                       on_error=lambda e: self.events.put(('error', e)), **self.settings()).start()
        except Exception as error:
            self.session = None
            self.quality.set(str(error))
            return
        self.apply_audio()

    def close_session(self):
        # Synchronous: the tuner must be free before rtl_sdr opens it again.
        session, self.session = self.session, None
        if session:
            session.stop()

    def stop(self):
        self.stop_scan()
        self.close_session()
        self.playing = None
        if self.block:
            self.title.set(f'DAB+ · blok {self.block} · zatrzymano')
        self.quality.set('Odbiór DAB+ zatrzymany.')
        closed = getattr(self.host, 'dab_closed', None)
        if closed:
            closed()

    def active(self):
        return self.session is not None or self.scanning

    def apply_audio(self):
        if not self.session:
            return
        h = self.host
        self.session.volume = (h.volume.get() / 100) if h.audio_enabled.get() else 0.0
        self.session.device = h.output_devices.get(h.output.get()) if hasattr(h, 'output_devices') else None

    # -- stations ----------------------------------------------------------
    def picked(self, event=None):
        selection = self.table.selection()
        if not selection or not self.session:
            return
        sid = selection[0]
        if sid == self.playing:
            return
        self.playing, self.slide_time = sid, None
        self.slide.configure(image=''); self.photo = None
        row = next((r for r in self.rows if r['sid'] == sid), None)
        self.station.set(row['label'] if row else sid)
        self.dls.set('')
        self.apply_audio()
        self.session.play(sid)
        dab.save_last(self.block, sid)

    def show(self, mux):
        info = dab.ensemble(mux)
        rows = dab.services(mux)
        if info['label']:
            self.title.set(f"DAB+ · {info['label']} · blok {self.block} · {dab.BLOCKS[self.block] / 1000:.3f} MHz · stacji: {len(rows)}")
        known = set(self.table.get_children())
        for row in rows:
            values = (row['label'], row['kind'], row['kbps'] or '', row['pty'])
            if row['sid'] in known:
                if self.table.item(row['sid'], 'values') != tuple(str(v) for v in values):
                    self.table.item(row['sid'], values=values)
            else:
                self.table.insert('', 'end', iid=row['sid'], values=values)
        if rows and len(rows) != len(self.rows):
            dab.remember(self.block, info['label'], len(rows), rows)
            if hasattr(self.host, 'band_tree'):
                self.host.band_tree.refresh_dab()
        self.rows = rows
        if rows and self.playing is None:
            last = dab.last(self.block)
            if last in self.table.get_children():
                self.table.selection_set(last); self.table.see(last)
        self.quality.set(dab.quality(info, rows, self.playing) or 'Brak synchronizacji — sprawdź antenę (pasmo III, pionowo).')
        row = next((r for r in rows if r['sid'] == self.playing), None)
        if row:
            if row['dls'] != self.dls.get():
                self.dls.set(row['dls'])
            if row['mot'] and row['mot'] != self.slide_time:
                self.slide_time = row['mot']
                session, sid = self.session, self.playing
                threading.Thread(target=lambda: self.events.put(('slide', (sid, session.slide(sid)))), daemon=True).start()
        self.apply_audio()

    def show_slide(self, sid, data):
        if sid != self.playing or not data:
            return
        try:
            from PIL import Image, ImageTk
            image = Image.open(io.BytesIO(data))
            image.thumbnail((240, 180))
            self.photo = ImageTk.PhotoImage(image)
            self.slide.configure(image=self.photo)
        except Exception:
            pass

    # -- scan --------------------------------------------------------------
    def scan(self):
        if self.scanning:
            self.stop_scan(); return
        self.close_session()
        self.scanning = True
        self.scan_stop = threading.Event()
        self.scan_button.configure(text='Przerwij skan')
        self.table.delete(*self.table.get_children())
        self.station.set(''); self.dls.set(''); self.slide.configure(image='')
        self.title.set('DAB+ · skan pasma III (5A–13F)')
        self.quality.set('Skanuję blok po bloku, ok. 8 s na blok…')
        settings = self.settings()
        stop = self.scan_stop

        def run():
            try:
                dab.scan(list(dab.BLOCKS), lambda b, label, rows: self.events.put(('scanned', (b, label, rows))), stop, **settings)
                self.events.put(('scan-done', None))
            except Exception as error:
                self.events.put(('scan-done', str(error)))
        threading.Thread(target=run, daemon=True).start()

    def stop_scan(self):
        if self.scanning:
            self.scan_stop.set()

    # -- events from threads -------------------------------------------------
    def pump(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'mux' and self.session:
                    self.show(value)
                elif kind == 'error':
                    self.quality.set(value)
                    if self.session and not self.session.alive():
                        self.close_session()
                elif kind == 'slide':
                    self.show_slide(*value)
                elif kind == 'scanned':
                    block, label, rows = value
                    found = sum(1 for v in dab.found().values() if v.get('services'))
                    self.quality.set(f'Blok {block}: ' + (f'{label or "multipleks"} — stacji: {len(rows)}' if rows else 'pusto')
                                     + f' · znalezione multipleksy: {found}')
                    if rows and hasattr(self.host, 'band_tree'):
                        self.host.band_tree.refresh_dab()
                elif kind == 'scan-done':
                    self.scanning = False
                    self.scan_button.configure(text='Skanuj wszystkie bloki')
                    found = dab.found()
                    self.title.set('DAB+ · skan zakończony')
                    self.quality.set(value or (f'Znalezione multipleksy: {len(found)}. Kliknij multipleks na liście po lewej.'
                                               if found else 'Nie znaleziono multipleksów DAB+. Sprawdź antenę (pasmo III, 174–240 MHz).'))
                    if hasattr(self.host, 'band_tree'):
                        self.host.band_tree.refresh_dab()
        except queue.Empty:
            pass
        try:
            self.after(250, self.pump)
        except tk.TclError:
            pass

    def destroy(self):
        self.stop_scan()
        if self.session:
            self.session.stop()
            self.session = None
        super().destroy()
