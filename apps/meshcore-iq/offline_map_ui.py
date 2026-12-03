"""Window 'Mapa offline': download Poland or the visible area from the Protomaps basemap (UX53-r30)."""
import queue
import shutil
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import offline_map as om


class Dialog:
    def __init__(self, parent, view_bbox=None, on_change=None):
        self.on_change = on_change
        self.view_bbox = view_bbox
        self.events = queue.Queue()
        self.job = None            # running Download
        self.build = None          # (url, header) of the newest build
        self.reader = None
        self.estimate_after = None
        self.estimated = None      # (key, bytes, tiles)
        self.closed = False
        self.downloading = False
        self.w = tk.Toplevel(parent)
        self.w.title('RadioMesh IQ — mapa offline')
        self.w.transient(parent.winfo_toplevel())
        self.w.protocol('WM_DELETE_WINDOW', self.close)
        f = ttk.Frame(self.w, padding=12)
        f.pack(fill='both', expand=True)
        ttk.Label(f, text='Mapa offline do pobrania', style='Title.TLabel').pack(anchor='w')
        ttk.Label(f, wraplength=520, style='MainMuted.TLabel',
                  text='Mapa działa bez internetu: drogi, ulice, rzeki, lasy, zabudowa i nazwy miejscowości. '
                       'Dane: © OpenStreetMap (licencja ODbL), przygotowane przez Protomaps. Program pobiera je '
                       'z kompilacji Protomaps, nie z serwera tile.openstreetmap.org (ten zabrania pobierania na później). '
                       'Do każdego pobrania dochodzi ogólna mapa Europy (kilkadziesiąt MB).').pack(anchor='w', pady=(2, 8))
        area = ttk.LabelFrame(f, text='Obszar', padding=8)
        area.pack(fill='x')
        self.area = tk.StringVar(value='Polska')
        ttk.Radiobutton(area, text='Polska', value='Polska', variable=self.area, command=self.changed).pack(anchor='w')
        row = ttk.Frame(area)
        row.pack(fill='x', pady=(2, 0))
        self.view_radio = ttk.Radiobutton(row, text='Obszar widoczny teraz na mapie', value='Widok',
                                          variable=self.area, command=self.changed)
        self.view_radio.pack(side='left')
        if not view_bbox:
            self.view_radio.state(['disabled'])
        ttk.Label(row, text='nazwa:').pack(side='left', padx=(12, 4))
        self.name = tk.StringVar(value='Obszar ' + time.strftime('%d.%m %H:%M'))
        ttk.Entry(row, textvariable=self.name, width=22).pack(side='left')
        if view_bbox:
            west, south, east, north = view_bbox
            ttk.Label(area, style='MainMuted.TLabel',
                      text=f'Widok: {south:.2f}–{north:.2f}° N, {west:.2f}–{east:.2f}° E').pack(anchor='w', pady=(2, 0))
        detail = ttk.LabelFrame(f, text='Szczegóły', padding=8)
        detail.pack(fill='x', pady=8)
        self.level = tk.IntVar(value=13)
        line = ttk.Frame(detail)
        line.pack(fill='x')
        self.level_text = tk.StringVar()
        ttk.Scale(line, from_=10, to=14, orient='horizontal', length=260, variable=self.level,
                  command=lambda value: self.changed(snap=True)).pack(side='left')
        ttk.Label(line, textvariable=self.level_text, width=30).pack(side='left', padx=8)
        self.size_text = tk.StringVar(value='Rozmiar: …')
        ttk.Label(detail, textvariable=self.size_text).pack(anchor='w', pady=(6, 0))
        ttk.Label(detail, style='MainMuted.TLabel', wraplength=520,
                  text='Przy większym przybliżeniu niż pobrane mapa powiększa najdokładniejszy poziom.').pack(anchor='w')
        progress_row = ttk.Frame(f)
        progress_row.pack(fill='x')
        self.progress = ttk.Progressbar(progress_row, maximum=1000)
        self.progress.pack(fill='x')
        self.status = tk.StringVar(value='')
        ttk.Label(progress_row, textvariable=self.status, wraplength=520).pack(anchor='w', pady=(2, 0))
        buttons = ttk.Frame(f)
        buttons.pack(fill='x', pady=8)
        self.download_button = ttk.Button(buttons, text='Pobierz', style='Accent.TButton', command=self.download)
        self.download_button.pack(side='left')
        self.cancel_button = ttk.Button(buttons, text='Przerwij', command=self.cancel, state='disabled')
        self.cancel_button.pack(side='left', padx=6)
        ttk.Button(buttons, text='Zamknij', command=self.close).pack(side='right')
        have = ttk.LabelFrame(f, text='Pobrane', padding=8)
        have.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(have, columns=('detail', 'date'), height=4)
        self.tree.heading('#0', text='Obszar')
        self.tree.heading('detail', text='Szczegóły')
        self.tree.heading('date', text='Pobrano')
        self.tree.column('#0', width=220)
        self.tree.column('detail', width=170)
        self.tree.column('date', width=100)
        self.tree.pack(fill='both', expand=True)
        bottom = ttk.Frame(have)
        bottom.pack(fill='x', pady=(4, 0))
        self.remove_button = ttk.Button(bottom, text='Usuń zaznaczony…', command=self.remove)
        self.remove_button.pack(side='left')
        self.total = tk.StringVar()
        ttk.Label(bottom, textvariable=self.total, style='MainMuted.TLabel').pack(side='right')
        self.store = om.Store()
        self.refresh_list()
        self.changed(snap=True)
        self.w.after(100, self.poll)

    # --- choices ----------------------------------------------------------------------------------
    def chosen(self):
        level = int(round(self.level.get()))
        if self.area.get() == 'Widok' and self.view_bbox:
            name, bbox = (self.name.get().strip() or 'Obszar'), tuple(self.view_bbox)
        else:
            name, bbox = om.POLAND
        europe_name, europe_bbox, europe_max = om.EUROPE
        return [europe_name, name], [(europe_bbox, 0, europe_max), (bbox, 0, level)], level

    def changed(self, snap=False):
        level = int(round(self.level.get()))
        if snap and self.level.get() != level:
            self.level.set(level)
        self.level_text.set(f'poziom {level}: {om.DETAIL.get(level, "")}')
        if self.estimate_after is not None:
            self.w.after_cancel(self.estimate_after)
        self.estimate_after = self.w.after(500, self.estimate)

    def estimate(self):
        self.estimate_after = None
        if self.downloading:
            return   # one network job at a time while downloading
        names, areas, level = self.chosen()
        key = (tuple(areas), level)
        if self.estimated and self.estimated[0] == key:
            return
        self.size_text.set(f'Rozmiar: liczę… ({om.tile_count(areas):,} kafelków)'.replace(',', ' '))
        self.start(areas, names, estimate_only=True, key=key)

    def start(self, areas, names, estimate_only, key=None):
        def report(kind, done, total):
            self.events.put((kind, done, total, key, estimate_only))

        def run():
            try:
                if self.build is None:
                    self.build = om.latest_build()
                    self.reader = om.pm.Reader(om.pm.http_fetch(self.build[0]))
                job = om.Download(self.build[0], areas, self.store if not estimate_only else None, report,
                                  estimate_only=estimate_only, names=names, reader=self.reader)
                if not estimate_only:
                    self.job = job
                job.run()
            except Exception as error:
                report('error', str(error), None)
        if not estimate_only:
            self.store.close()
            self.store = om.Store()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.runner = thread

    # --- download -----------------------------------------------------------------------------------
    def download(self):
        names, areas, level = self.chosen()
        size = self.estimated[1] if self.estimated and self.estimated[0] == (tuple(areas), level) else None
        if size:
            free = shutil.disk_usage(om.store_path().parent if om.store_path().parent.exists() else om.store_path().anchor).free
            if free < size * 1.3:
                messagebox.showerror('Mapa offline', f'Za mało miejsca na dysku: potrzeba ok. {om.human(size * 1.3)}, '
                                     f'wolne {om.human(free)}.', parent=self.w)
                return
        self.download_button.state(['disabled'])
        self.cancel_button.state(['!disabled'])
        self.remove_button.state(['disabled'])
        self.status.set('Szukam najnowszej mapy Protomaps…')
        self.progress.configure(value=0)
        self.downloading = True
        self.start(areas, names, estimate_only=False)

    def cancel(self):
        if self.job is not None:
            self.job.cancel.set()
        self.status.set('Przerywam… Pobrane części zostają, kolejne pobranie dokończy resztę.')

    def poll(self):
        if self.closed:
            return
        while True:
            try:
                kind, done, total, key, estimate_only = self.events.get_nowait()
            except queue.Empty:
                break
            if estimate_only:
                if kind == 'size':
                    self.estimated = (key, done, total)
                    try:
                        free = shutil.disk_usage(om.store_path().parent if om.store_path().parent.exists()
                                                 else om.store_path().anchor).free
                        room = f' · wolne na dysku: {om.human(free)}'
                    except OSError:
                        room = ''
                    self.size_text.set(f'Rozmiar: ok. {om.human(done)} · {total:,} kafelków{room}'.replace(',', ' '))
                elif kind == 'error':
                    self.size_text.set(f'Rozmiar: nie udało się sprawdzić ({done}). Sprawdź internet.')
                continue
            if kind == 'plan':
                self.status.set('Sprawdzam, które kafelki są potrzebne…')
            elif kind == 'size':
                self.status.set(f'Do pobrania: {om.human(done)} ({total:,} kafelków)'.replace(',', ' '))
            elif kind == 'data':
                self.progress.configure(value=1000 * done / max(1, total))
                self.status.set(f'Pobrano {om.human(done)} z {om.human(total)}')
            elif kind in ('done', 'cancelled', 'error'):
                self.downloading = False
                self.download_button.state(['!disabled'])
                self.cancel_button.state(['disabled'])
                self.remove_button.state(['!disabled'])
                if kind == 'done':
                    self.progress.configure(value=1000)
                    self.status.set('Gotowe. Mapa offline jest w widoku „Mapa offline”.')
                elif kind == 'cancelled':
                    self.status.set('Przerwano. Pobrane części zostały zapisane.')
                else:
                    self.status.set(f'Błąd: {done}')
                self.store.close()
                self.store = om.Store()
                self.refresh_list()
                if kind == 'done' and self.on_change:
                    self.on_change()
        self.w.after(150, self.poll)

    # --- list ---------------------------------------------------------------------------------------
    def refresh_list(self):
        self.tree.delete(*self.tree.get_children())
        try:
            areas = self.store.areas() if self.store.exists() else []
        except Exception:
            areas = []
        for area in areas:
            level = area.get('max_zoom')
            self.tree.insert('', 'end', text=area['name'], values=(f'{level} · {om.DETAIL.get(level, "przegląd")}',
                                                                  area.get('date', '')))
        self.total.set(f'Na dysku: {om.human(self.store.size())}' if areas else 'Nic nie pobrano.')

    def remove(self):
        item = self.tree.focus()
        if not item:
            return
        name = self.tree.item(item, 'text')
        if not messagebox.askyesno('Mapa offline', f'Usunąć „{name}” z dysku? Mapy tego obszaru trzeba będzie pobrać '
                                   'ponownie.', parent=self.w):
            return
        self.store.remove_area(name)
        self.refresh_list()
        if self.on_change:
            self.on_change()

    def close(self):
        if self.downloading:
            if not messagebox.askyesno('Mapa offline', 'Pobieranie trwa. Przerwać i zamknąć? Pobrane części zostaną.',
                                       parent=self.w):
                return
            self.job.cancel.set()
        self.closed = True
        self.store.close()
        self.w.destroy()
