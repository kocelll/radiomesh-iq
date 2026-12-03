"""Receive and display radiosonde positions and flight tracks."""
from collections import deque
import json
import math
from pathlib import Path
import queue
import socket
import threading
import time
import tkinter as tk
from tkinter import ttk
from webbrowser import open_new_tab

import radiosonde
from ui_theme import LIGHT, palette


from view_layout import fit_window


class Window:
    def __init__(self, parent, tune, scan, receiver_available=lambda: True):
        self.tune = tune
        self.receiver_available = receiver_available
        self.thread = None
        self.stop = threading.Event()
        self.rf_events = queue.SimpleQueue()
        self.tracks = {}
        self.rf_count = 0
        self.locked = None
        self.reacquiring = False
        self.focus_sonde = None
        self.map_signature = None
        self.zoom = 1.
        try:
            self.land = json.loads(Path(__file__).with_name('map-land.geojson').read_text(encoding='utf-8'))['features']
        except (OSError, ValueError, KeyError):
            self.land = []
        self.closed = False
        self.udp = None
        self.events = queue.SimpleQueue()
        self.online = {}
        self.positions = {}
        self.local = {}
        self.origin = (52.23, 21.01)
        self.w = tk.Toplevel(parent)
        self.w.title('RadioMesh IQ — namierzanie radiosond')
        fit_window(self.w,1120,790,900,610)
        self.w.protocol('WM_DELETE_WINDOW', self.close)
        body = ttk.Frame(self.w, padding=12)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='Radiosondy · GPS i trasa lotu', style='Title.TLabel').pack(anchor='w')
        radio = ttk.Frame(body)
        radio.pack(fill='x', pady=6)
        self.radio_vars = {}
        self.radio_entries = []
        for key, label, value in (('frequency','MHz','403.000'), ('index','Indeks USB','0'),
                                  ('gain','Gain dB (0 AUTO)','0'), ('ppm','PPM','0')):
            ttk.Label(radio, text=label).pack(side='left', padx=(0, 3))
            var = self.radio_vars[key] = tk.StringVar(value=value)
            entry = ttk.Entry(radio, textvariable=var, width=10)
            entry.pack(side='left', padx=(0, 8))
            self.radio_entries.append(entry)
        self.start_button = ttk.Button(radio, text='Start RTL-SDR · RS41', command=self.start_rtl, style='Start.TButton')
        self.start_button.pack(side='left')
        self.scan_button = ttk.Button(radio, text='Auto skan RS41', command=lambda:self.start_rtl(automatic=True))
        self.scan_button.pack(side='left', padx=4)
        self.stop_button = ttk.Button(radio, text='Stop RTL', command=self.stop.set, state='disabled')
        self.stop_button.pack(side='left', padx=4)
        from view_layout import wrap_toolbar
        wrap_toolbar(radio)
        self.rf_status = tk.StringVar(value='Skan RS41 obejmuje 400,15–406 MHz. Możesz też podać częstotliwość.')
        from receiver_health import Monitor
        from level_meter import LevelMeter
        self.health = Monitor()
        rf_row = ttk.Frame(body)
        rf_row.pack(fill='x')
        LevelMeter(rf_row, self.health).pack(side='right')
        ttk.Label(rf_row, textvariable=self.rf_status).pack(side='left')
        controls = ttk.Frame(body)
        controls.pack(fill='x', pady=8)
        self.lat, self.lon, self.radius = (tk.StringVar(value=value) for value in ('52.23','21.01','450'))
        for label, variable in (('Szerokość °',self.lat),('Długość °',self.lon),('Promień km',self.radius)):
            ttk.Label(controls,text=label).pack(side='left')
            ttk.Entry(controls,textvariable=variable,width=9).pack(side='left',padx=(3,8))
        self.refresh_button = ttk.Button(controls,text='Pobierz z SondeHub',command=self.refresh)
        self.refresh_button.pack(side='left',padx=4)
        self.local_button = ttk.Button(controls,text='Włącz auto_rx · UDP',command=self.toggle_udp)
        self.local_button.pack(side='left',padx=4)
        wrap_toolbar(controls)
        columns = ('id','model','freq','height','age','distance','bearing','source')
        labels = ('Numer sondy','Typ','MHz','Wysokość m','Wiek','Odległość km','Azymut °','Źródło')
        views=ttk.Panedwindow(body,orient='vertical')
        views.pack(fill='both',expand=True)
        frame = ttk.Frame(views)
        views.add(frame,weight=1)
        map_page=ttk.Frame(views)
        views.add(map_page,weight=3)
        horizontal = ttk.Scrollbar(frame, orient='horizontal')
        horizontal.pack(side='bottom', fill='x')
        self.table = ttk.Treeview(frame,columns=columns,show='headings',selectmode='browse',height=3)
        for col, label, width in zip(columns,labels,(145,115,100,105,80,115,85,130)):
            self.table.heading(col,text=label)
            self.table.column(col,width=width,anchor='w')
        scroll = ttk.Scrollbar(frame,command=self.table.yview)
        horizontal.configure(command=self.table.xview)
        self.table.configure(yscrollcommand=scroll.set,xscrollcommand=horizontal.set)
        self.table.pack(side='left',fill='both',expand=True)
        scroll.pack(side='right',fill='y')
        self.table.bind('<<TreeviewSelect>>',self.select_position)
        self.details = tk.StringVar(value='Wybierz sondę, aby zobaczyć współrzędne.')
        self.status = tk.StringVar(value='Pozycja odniesienia: Warszawa. Wpisz swoje współrzędne, aby obliczyć azymut i odległość.')
        ttk.Label(map_page,textvariable=self.details).pack(anchor='w',pady=4)
        ttk.Label(map_page,textvariable=self.status,wraplength=990).pack(anchor='w')
        actions = ttk.Frame(map_page)
        actions.pack(fill='x',pady=6)
        ttk.Button(actions,text='Pozycja w przeglądarce',command=self.show_map).pack(side='left',padx=(0,4))
        ttk.Button(actions,text='Ustaw MHz z listy',command=self.set_frequency).pack(side='left',padx=4)
        ttk.Button(actions,text='Nasłuchaj wybranej częstotliwości',command=self.listen).pack(side='left',padx=4)
        ttk.Button(actions,text='Skaner pasma sond',command=scan).pack(side='left',padx=4)
        ttk.Label(actions,text='SondeHub · CC BY-SA 2.0').pack(side='right')
        wrap_toolbar(actions)
        map_bar = ttk.Frame(map_page)
        map_bar.pack(fill='x',pady=(2,4))
        ttk.Label(map_bar,text='Mapa offline · turkus: ślad RTL-SDR · szary: punkt odniesienia').pack(side='left')
        for label, factor in (('Dopasuj',None), ('−',1/1.4), ('+',1.4)):
            ttk.Button(map_bar,text=label,width=8,command=lambda factor=factor:self.zoom_map(factor)).pack(side='right',padx=2)
        self.canvas = tk.Canvas(map_page, height=300, highlightthickness=0)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda event:self.draw_map())
        from preferences import PaneLayout, Preferences
        self.view_preferences=Preferences('radiosonde_view',self.w,{})
        self.view_layout=PaneLayout(views,'Wysokość tabeli',lower_grows=False)
        self.view_layout.ratios=self.view_preferences.restore().get('panes',{})
        views.bind('<Configure>',lambda event:self.view_layout.apply('normal',[.28]))
        self.timer = self.w.after(250,self.poll)

    def start_rtl(self, automatic=False):
        if self.thread is not None:
            return
        if not self.receiver_available():
            self.rf_status.set('Zatrzymaj odbiór RTL-SDR w drugim oknie RadioMesh IQ.')
            return
        try:
            values = {key: var.get().replace(',','.') for key,var in self.radio_vars.items()}
            config = dict(index=int(values['index']),gain=float(values['gain']),ppm=int(values['ppm']))
            if not (0 <= config['index'] <= 255 and 0 <= config['gain'] <= 60
                    and -200 <= config['ppm'] <= 200):
                raise ValueError
            if not automatic:
                config['frequency'] = round(float(values['frequency'])*1e6)
                if not 400_150_000 <= config['frequency'] <= 406_000_000:
                    raise ValueError
            self.location()
        except (ValueError, OverflowError):
            self.rf_status.set('Sprawdź MHz (400,15–406), indeks USB, gain (0–60), PPM i punkt odniesienia.')
            return

        from rs41 import receive
        from rs41_scan import scan

        def publish(position):
            self.rf_events.put(('position',position))

        def log(line):
            self.rf_events.put(('log',line.strip()))

        def worker():
            try:
                if automatic:
                    scan(config,self.stop,publish,log,
                         lambda low,high:self.rf_events.put(('scan',(low,high))),
                         lambda position:self.rf_events.put(('lock',position)),
                         lambda position:self.rf_events.put(('loss',position)),
                         on_input=self.health.feed)
                else:
                    receive(config,self.stop,publish,log,on_input=self.health.feed)
            except Exception as error:
                self.rf_events.put(('error',str(error)))

        self.stop.clear()
        self.health.reset()
        self.rf_count = 0
        self.locked = None
        self.reacquiring = False
        self.focus_sonde = None
        self.last_rf_log = ''
        self.rf_status.set('RTL-SDR · uruchamianie skanu RS41…' if automatic else
                           'RTL-SDR · oczekiwanie na poprawną ramkę GPS RS41…')
        self.set_running(True)
        self.thread = threading.Thread(target=worker,daemon=True)
        self.thread.start()

    def set_running(self, running):
        for widget in [self.start_button,self.scan_button,*self.radio_entries]:
            widget.state(['disabled' if running else '!disabled'])
        self.stop_button.state(['!disabled' if running else 'disabled'])

    def set_frequency(self):
        p = self.selected()
        if self.thread and self.thread.is_alive():
            self.rf_status.set('Kliknij Stop RTL przed zmianą częstotliwości.')
        elif p and p.frequency:
            self.radio_vars['frequency'].set(f'{p.frequency/1e6:.6f}')
        else:
            self.rf_status.set('Wybierz sondę ze znaną częstotliwością.')

    def poll_rtl(self):
        while True:
            try:
                kind, item = self.rf_events.get_nowait()
            except queue.Empty:
                break
            if kind == 'position':
                trail = self.tracks.setdefault(item.serial,deque(maxlen=7200))
                trail.append(item)
                self.rf_count += 1
                prefix = f'Śledzenie {self.locked/1e6:.6f} MHz' if self.locked else 'RTL-SDR'
                self.rf_status.set(f'{prefix} · {self.rf_count} pozycji GPS · ostatnia sonda {item.serial}')
            elif kind == 'scan':
                low,high = item
                prefix = 'Wznowiony skan RS41' if self.reacquiring else 'Skan RS41'
                self.rf_status.set(f'{prefix} · {low/1e6:.3f}–{high/1e6:.3f} MHz')
            elif kind == 'lock':
                self.locked = item.frequency
                self.reacquiring = False
                self.focus_sonde = item.serial
                self.radio_vars['frequency'].set(f'{item.frequency/1e6:.6f}')
            elif kind == 'loss':
                self.locked = None
                self.reacquiring = True
                self.rf_status.set(f'Utracono pozycję {item.serial} · wznawianie skanu RS41')
            elif item:
                self.last_rf_log = item
                if kind == 'error':
                    self.rf_status.set(f'RTL-SDR · {item}')
        if self.thread and not self.thread.is_alive():
            self.thread = None
            self.set_running(False)
            detail = f'{self.rf_count} pozycji GPS' if self.rf_count else (self.last_rf_log or 'brak pozycji GPS')
            self.rf_status.set(f'RTL-SDR · odbiór zakończony · {detail}')

    def location(self):
        self.origin = radiosonde.coordinates(self.lat.get().replace(',','.'),self.lon.get().replace(',','.'))
        return self.origin

    def refresh(self):
        try:
            lat, lon = self.location()
            radius = radiosonde.number(self.radius.get().replace(',','.'))
            if radius is None or not 1 <= radius <= 1500:
                raise ValueError('Promień musi wynosić 1–1500 km.')
        except ValueError as error:
            self.status.set(str(error))
            return
        self.refresh_button.state(['disabled'])
        self.status.set('Pobieranie ostatnich pozycji z SondeHub…')

        def worker():
            try:
                self.events.put((radiosonde.fetch(lat,lon,radius),None))
            except (OSError, ValueError) as error:
                self.events.put((None,str(error)))

        threading.Thread(target=worker,daemon=True).start()

    def toggle_udp(self):
        if self.udp is not None:
            self.udp.close()
            self.udp = None
            self.local_button.configure(text='Włącz auto_rx · UDP')
            self.status.set('Nasłuch UDP wyłączony. Zachowano ostatnie pozycje.')
            return
        try:
            self.location()
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as listener:
                listener.bind(('127.0.0.1',55673))
                listener.setblocking(False)
                self.udp = listener.dup()
        except (OSError, ValueError) as error:
            self.status.set(f'auto_rx · {error}')
            return
        self.local_button.configure(text='Wyłącz auto_rx · UDP')
        self.status.set('Czekam na PAYLOAD_SUMMARY z auto_rx na 127.0.0.1:55673.')

    def poll(self):
        self.poll_rtl()
        try:
            positions, error = self.events.get_nowait()
        except queue.Empty:
            pass
        else:
            self.refresh_button.state(['!disabled'])
            if error is not None:
                self.status.set('SondeHub · ' + error)
            else:
                self.online = {p.serial:p for p in positions}
                self.status.set(f'SondeHub · ostatnie pozycje: {len(positions)}')
        if self.udp is not None:
            try:
                for _ in range(32):
                    packet = self.udp.recv(8192)
                    position = radiosonde.from_udp(packet)
                    if position is not None:
                        self.local[position.serial] = position
            except BlockingIOError:
                pass
            except OSError as error:
                self.toggle_udp()
                self.status.set(f'auto_rx · {error}')
        self.draw()
        self.timer = self.w.after(1000,self.poll)

    def draw(self):
        now = time.time()
        self.local = {key:p for key,p in self.local.items() if now-p.timestamp <= 21600}
        latest = dict(self.online)
        for key, position in self.local.items():
            if key not in latest or position.timestamp >= latest[key].timestamp:
                latest[key] = position
        for key, trail in self.tracks.items():
            latest[key] = trail[-1]
        self.positions = latest
        for key in set(self.table.get_children())-latest.keys():
            self.table.delete(key)
        for key, p in sorted(latest.items(),key=lambda item:-item[1].timestamp):
            distance, bearing = radiosonde.distance_bearing(self.origin,(p.lat,p.lon))
            age = max(0,int(now-p.timestamp))
            values = (key,p.model,f'{p.frequency/1e6:.4f}' if p.frequency else '—',
                      f'{p.altitude:.0f}' if p.altitude is not None else '—',
                      f'{age//60} min' if age>=60 else f'{age} s',f'{distance:.1f}',
                      f'{bearing:.0f}' if bearing is not None else '—',p.source)
            if self.table.exists(key):
                self.table.item(key,values=values)
            else:
                self.table.insert('','end',iid=key,values=values)
        if self.focus_sonde in latest:
            self.table.selection_set(self.focus_sonde)
            self.table.see(self.focus_sonde)
            self.focus_sonde = None
        elif not self.table.selection() and self.tracks:
            newest = max(self.tracks.values(),key=lambda trail:trail[-1].timestamp)[-1]
            self.table.selection_set(newest.serial)
        self.show_position()
        self.draw_map()

    def select_position(self,event=None):
        self.zoom = 1.
        self.show_position()
        self.draw_map()

    def zoom_map(self,factor):
        self.zoom = 1. if factor is None else max(.2,min(50.,self.zoom*factor))
        self.draw_map()

    def draw_map(self):
        from offline_details import draw as draw_details

        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        p = self.selected()
        trail = self.tracks.get(p.serial) if p else None
        points = [(point.lat,point.lon) for point in trail] if trail else [(p.lat,p.lon)] if p else []
        colors = palette()
        signature = (w,h,p,self.zoom,self.origin,colors['panel'])
        if signature == self.map_signature:
            return
        self.map_signature = signature
        c.delete('all')
        light = colors is LIGHT
        c.configure(background='#cde7eb' if light else '#0d2336')
        if points:
            south,north = min(lat for lat,_ in points),max(lat for lat,_ in points)
            origin_lon = points[-1][1]
            offsets = [(lon-origin_lon+180)%360-180 for _,lon in points]
            west,east = min(offsets),max(offsets)
            center = ((south+north)/2,origin_lon+(west+east)/2)
        else:
            center = self.origin
            south,north,west,east = 0.,5.,0.,7.
        aspect = max(.12,math.cos(math.radians(center[0])))
        scale = self.zoom*min(max(1,w-80)/max(.25,(east-west)*aspect),
                              max(1,h-70)/max(.25,north-south))

        def xy(lat,lon):
            return (w/2+((lon-center[1]+180)%360-180)*scale*aspect,
                    h/2-(lat-center[0])*scale)

        for feature in self.land:
            geo = feature['geometry']
            polygons = geo['coordinates'] if geo['type']=='MultiPolygon' else [geo['coordinates']]
            for polygon in polygons:
                # Use unwrapped projection for the background polygon to avoid seams on the map.
                coords = [(w/2+(lon-center[1])*scale*aspect,h/2-(lat-center[0])*scale)
                          for lon,lat in polygon[0]]
                xs,ys = zip(*coords)
                if max(xs)>=0 and min(xs)<=w and max(ys)>=0 and min(ys)<=h:
                    c.create_polygon(coords,fill='#eef2e7' if light else '#20394c',
                                     outline='#98b7ba' if light else '#36546b')
        draw_details(c,xy,w,h,light=light)
        x,y = xy(*self.origin)
        c.create_oval(x-4,y-4,x+4,y+4,fill='#80929a',outline='')
        if points:
            if len(points)>1:
                c.create_line([coordinate for point in points for coordinate in xy(*point)],
                              fill='#007f84' if light else '#38e2df',width=3)
            x,y = xy(*points[-1])
            c.create_oval(x-5,y-5,x+5,y+5,fill='#ff9d44',outline=colors['text'],width=2)
            c.create_text(x+10,y-8,text=p.serial,fill=colors['text'],anchor='sw')
        else:
            c.create_text(w/2,18,text='Wybierz sondę lub rozpocznij odbiór RS41.',
                          fill=colors['text'])

    def selected(self):
        selected = self.table.selection()
        return self.positions.get(selected[0]) if selected else None

    def show_position(self):
        p = self.selected()
        self.details.set(f'{p.serial} · {p.lat:.6f}, {p.lon:.6f}' if p else 'Wybierz sondę, aby zobaczyć współrzędne.')

    def show_map(self):
        p = self.selected()
        if p is not None:
            open_new_tab(f'https://www.openstreetmap.org/?mlat={p.lat:.6f}&mlon={p.lon:.6f}#map=15/{p.lat:.6f}/{p.lon:.6f}')

    def listen(self):
        p = self.selected()
        if p is None or p.frequency is None:
            self.status.set('Wybierz sondę ze znaną częstotliwością.')
        else:
            self.tune(dict(frequency=p.frequency,mode='NFM',name=f'{p.serial} · {p.model}',
                           step='1 kHz',filter_hz=16000))

    def close(self):
        self.view_layout.capture()
        self.view_preferences.save({'panes':self.view_layout.ratios})
        self.closed = True
        self.stop.set()
        self.w.after_cancel(self.timer)
        if self.udp is not None:
            self.udp.close()
        self.w.destroy()
