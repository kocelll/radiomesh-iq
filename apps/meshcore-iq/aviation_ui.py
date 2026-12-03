"""Local aviation receiver and explicitly attributed internet position feeds."""
from pathlib import Path
import json,queue,threading,time,wave,re,os,subprocess
import numpy as np
from aviation import Aircraft,PPM,packet,beacon_audio,beacon_id
from ui_theme import LIGHT,palette
from spectrum_controls import PREVIEW_INPUT_HZ
from acars import RF_RATE as ACARS_RATE
import vdl2

ACARS_MODE = 'ACARS VHF'
ACARS_CENTER = 131_675_000
USB_SOURCES = ('RTL-SDR USB','SDRplay USB')
MESSAGE_MODES = (ACARS_MODE, vdl2.MODE)

LF_EXPERIMENTAL_MIN=150000      # RTL-SDR Blog V4 is rated from 500 kHz; 150–500 kHz works with a good antenna, no guarantee
LF_RATED_MIN=500000
LF_CENTER_SHIFT=30000           # NDB on RTL: tune 30 kHz above the beacon

def lf_note(beacon_hz):
    if beacon_hz<LF_RATED_MIN:
        return (f'RTL-SDR · {beacon_hz/1000:g} kHz: tryb eksperymentalny – poniżej 500 kHz, czyli poza specyfikacją '
                'RTL-SDR Blog V4. Potrzebna długa antena drutowa; czułość jest mniejsza, a silne stacje mogą przesterować '
                'odbiornik (zmniejsz wzmocnienie). Wymaga V4 z wbudowanym konwerterem KF – starsze RTL-SDR tego nie odbiorą.')
    return f'RTL-SDR · {beacon_hz/1000:g} kHz: fale krótkie/średnie przez konwerter KF RTL-SDR Blog V4.'

def rtl_stream(cfg,stop,on_block,on_log,*,on_raw=None):
    if cfg.get('source','').startswith('SDRplay'):
        from sdrplay_input import stream
        return stream(cfg,stop,on_block,on_log)
    from rtl_input import executable,raw_iq,stream_process
    rate=int(cfg['rate'])
    # Use a power-of-two USB buffer covering at most about 33 ms of I/Q.
    buffer_bytes=1 << max(9,(rate//15).bit_length()-1)
    block_bytes=min(40000,max(8192,2*(rate//50)))
    args=[str(executable()),'-d',str(cfg['index']),'-f',str(cfg['frequency']),'-s',str(rate),'-g',str(cfg['gain']),'-p',str(cfg['ppm']),'-b',str(buffer_bytes),'-']
    def raw_block(raw):
        on_block(raw_iq(raw))
        if on_raw is not None:on_raw(raw)
    return stream_process(args,stop,raw_block,on_log,block_bytes=block_bytes,bias_index=cfg['index'],biastee=cfg.get('biastee',False))

from view_layout import fit_window


class Window:
    def __init__(self,parent,output,on_airband=None,host=None):
        import tkinter as tk
        from tkinter import ttk
        from tkinter.font import Font
        self.tk=tk;self.output=Path(output);self.q=queue.Queue(maxsize=4000)
        self.stop=threading.Event();self.stop.set();self.thread=None;self.closed=False
        self.aircraft=Aircraft();self.scale=40.;self.center=(52.,19.);self.drag=None;self.generation=0
        self.preview_lock=threading.Lock();self.preview=None;self.preview_at=0;self.sample_count=0;self.packet_count=0;self.sample_at=0
        # host: an embedded_view.Host inside the main window (one-window layout) instead of a Toplevel.
        if host is not None:self.w=host;self.w.title('RadioMesh IQ — lotnictwo: ADS-B / ACARS / VDL2 / NDB / VOR')
        else:self.w=tk.Toplevel(parent);self.w.title('RadioMesh IQ — lotnictwo: ADS-B / ACARS / VDL2 / NDB / VOR');fit_window(self.w,1150,850,980,680)
        from receiver_health import Monitor,popup
        self.health=Monitor();self.health_text=tk.StringVar(value=self.health.summary())
        from click_tuning import Retune
        self.live_input=False
        from scanner_tuning import Tuning
        self.beacon_tuning=Tuning()
        self.retuner=Retune(self.w,lambda:self.thread if self.live_input else None,self.stop,self.start,lambda s:self.status.set(s))
        f=ttk.Frame(self.w,padding=8);f.pack(fill='both',expand=True)
        self.expanded=False;self.expanded_target='map'
        self.table_visible=True;self.full_table_visible=False
        title=ttk.Frame(f);title.pack(fill='x',pady=(0,4))
        if host is None:
            ttk.Label(title,text='Lotnictwo / mapa',style='Title.TLabel').pack(side='left')
            from ui_theme import selector as theme_selector
            theme_selector(title)
        header=ttk.Frame(f);header.pack(fill='x',pady=4)
        ttk.Button(header,text='Start',command=self.start,style='Start.TButton').pack(side='left',padx=3)
        ttk.Button(header,text='Stop',command=self.retuner.cancel).pack(side='left',padx=3)
        if on_airband:
            ttk.Button(header,text='Nasłuch AM lotnicze',command=on_airband).pack(side='left',padx=3)
        self.tools=ttk.LabelFrame(f,text='Narzędzia',padding=6)
        self.tool_actions=ttk.Frame(self.tools);self.tool_actions.pack(fill='x')
        ttk.Button(self.tool_actions,text='Stan odbiornika',command=lambda:popup(self.w,self.health_text)).pack(side='left',padx=3)
        self.expand_button=ttk.Button(title,text='Powiększ mapę · F11',command=self.toggle_full)
        self.expand_button.pack(side='right')
        ttk.Button(title,text='Pełne widmo',command=lambda:self.expand_map(True,'spectrum')).pack(side='left',padx=3)
        self.expand_table_button=ttk.Button(title,text='Pełna tabela',command=lambda:self.expand_map(True,'table'))
        self.expand_table_button.pack(side='left',padx=3)
        self.vdl2_spectrum_button=ttk.Button(title,command=self.toggle_spectrum)
        self.vdl2_filter_controls=ttk.Frame(title)
        self.vdl2_filter=self.tk.StringVar(value=vdl2.FILTER_CHOICES[vdl2.MAX_PPM])
        ttk.Label(self.vdl2_filter_controls,text='Filtr VDL2').pack(side='left',padx=(2,5))
        self.vdl2_filter_picker=ttk.Combobox(self.vdl2_filter_controls,textvariable=self.vdl2_filter,
                                             values=vdl2.FILTER_CHOICES,width=10,state='readonly')
        self.vdl2_filter_picker.pack(side='left')
        self.map_tools=ttk.Frame(f,style='MapBar.TFrame',padding=3)
        self.map_tools.pack(fill='x')
        for label,fn in [('+',lambda:self.zoom(1.4)),('−',lambda:self.zoom(1/1.4)),('Polska',self.home)]:
            ttk.Button(self.map_tools,text=label,command=fn,style='MapBar.TButton').pack(side='left',padx=3)
        self.table_button=ttk.Button(self.map_tools,text='Samoloty ▴',command=self.toggle_table,style='MapBar.TButton')
        self.table_button.pack(side='right',padx=3)
        self.spectrum_button=ttk.Button(self.map_tools,text='Widmo ▾',command=self.toggle_spectrum,style='MapBar.TButton')
        self.spectrum_button.pack(side='right',padx=3)
        mapbar=ttk.Frame(self.tools);mapbar.pack(fill='x',pady=(0,3))
        self.map_labels=tk.BooleanVar(value=True);self.map_trails=tk.BooleanVar(value=True)
        self.map_airports=tk.BooleanVar(value=False)
        self.selected_airport=None
        ttk.Checkbutton(mapbar,text='Lotniska po przybliżeniu',variable=self.map_airports,command=self.draw).pack(side='left',padx=4)
        ttk.Checkbutton(mapbar,text='Podpisy bez nakładania',variable=self.map_labels,command=self.draw).pack(side='left')
        ttk.Checkbutton(mapbar,text='Ślady do 5 min',variable=self.map_trails,command=self.draw).pack(side='left',padx=8)
        ttk.Button(mapbar,text='Wybrany → środek mapy',command=self.center_selected).pack(side='left')
        self.follow_aircraft=tk.BooleanVar(value=False)
        ttk.Checkbutton(mapbar,text='Śledź samolot',variable=self.follow_aircraft,command=self.toggle_aircraft_follow).pack(side='left',padx=4)
        ttk.Button(self.tools,text='Historia samolotu…',command=self.open_aircraft_history).pack(anchor='w',pady=2)
        ttk.Label(self.tools,text='Szare: >30 s · jasnoszare: >120 s · znikają po 5 min').pack(anchor='w',pady=4)
        self.controls=ttk.LabelFrame(f,text='Odbiornik i źródło danych',padding=8);self.controls.pack(fill='x')
        row=ttk.Frame(header)
        row.pack(side='left',padx=3)
        self.mode=tk.StringVar(value='ADS-B 1090 MHz')
        self.mode_picker=ttk.Combobox(row,textvariable=self.mode,values=['ADS-B 1090 MHz',*MESSAGE_MODES,'NDB — identyfikacja AM','VOR — identyfikacja AM'],state='readonly',width=22)
        self.mode_picker.pack(side='left');self.mode_picker.bind('<<ComboboxSelected>>',self.mode_changed)
        self.source=tk.StringVar(value='RTL-SDR USB');self.network_count=0
        self.source_picker=ttk.Combobox(row,textvariable=self.source,values=['RTL-SDR USB','SDRplay USB','Audio AM / Malahit RX','Malahit / stereo I/Q','Sieć — aircraft.json','Sieć — ADSB.lol','Sieć — ADSB.fi','Sieć — OGN'],state='readonly',width=19)
        self.source_picker.pack(side='left',padx=4);self.source_picker.bind('<<ComboboxSelected>>',self.source_changed)
        self.all_sources=self.source_picker['values']
        self.previous_source=None
        self.feed_url=tk.StringVar(value='http://127.0.0.1:8080/data/aircraft.json')
        self.map_style=tk.StringVar(value='Mapa offline');self.tiles=None
        self.add_map_picker(self.map_tools).pack(side='left',padx=6,before=self.map_tools.winfo_children()[0])
        from sdrplay_controls import Controls
        self.rsp=Controls(self.controls,self.source)
        self.network_settings=ttk.Frame(self.controls);self.network_settings.pack(fill='x',pady=4)
        row=self.network_settings
        ttk.Label(row,text='Źródło sieciowe:').pack(side='left')
        self.url_entry=ttk.Entry(row,textvariable=self.feed_url);self.url_entry.pack(side='left',fill='x',expand=True,padx=6)
        ttk.Button(row,text='Użyj ADSB.lol',command=self.use_public_feed).pack(side='left')
        self.area_settings=ttk.Frame(self.controls);self.area_settings.pack(fill='x')
        row=ttk.Frame(self.area_settings);row.pack(fill='x',pady=4)
        self.area={}
        for key,label,value in [('lat','Szerokość °','54.42'),('lon','Długość °','16.41'),('radius','Promień km','150'),('interval','Odświeżanie s','10')]:
            ttk.Label(row,text=label).pack(side='left',padx=3)
            self.area[key]=tk.StringVar(value=value);ttk.Entry(row,textvariable=self.area[key],width=9).pack(side='left')
        row=ttk.Frame(self.area_settings);row.pack(fill='x',pady=3)
        ttk.Button(row,text='Środek mapy → obszar',command=self.area_from_map).pack(side='left',padx=6)
        ttk.Button(row,text='Wybierz na mapie',command=self.choose_area).pack(side='left',padx=3)
        self.picking_area=False;self.query_area=None
        self.area_hint=tk.StringVar(value='Obszar: wybierz punkt na mapie lub jej środek i promień, następnie Start. Zmiany podczas odbioru: Stop → Start.')
        ttk.Label(self.area_settings,textvariable=self.area_hint,wraplength=1100).pack(anchor='w')
        self.attribution=tk.StringVar(value='Źródło: lokalny odbiornik / nagranie')
        self.vars={};self.radio_entries={}
        self.radio_settings=ttk.Frame(self.controls);self.radio_settings.pack(fill='x')
        row=ttk.Frame(self.radio_settings);row.pack(fill='x',pady=5)
        for i,(k,label,value) in enumerate([('frequency','RF Hz','1090000000'),('rate','Hz próbkowania','2000000'),('index','RTL indeks','0'),('gain','Gain dB','28'),('ppm','PPM','0'),('tone','Ton ID Hz','1020')]):
            cell=ttk.Frame(row);cell.grid(row=i//3,column=i%3,sticky='ew',padx=4,pady=2);row.columnconfigure(i%3,weight=1)
            ttk.Label(cell,text=label).pack(anchor='w');v=tk.StringVar(value=value);self.vars[k]=v
            self.radio_entries[k]=ttk.Entry(cell,textvariable=v,width=12);self.radio_entries[k].pack(fill='x')
        self.device=ttk.Combobox(self.radio_settings,state='readonly',width=30);self.device.pack(fill='x')
        self.biastee=tk.BooleanVar(value=False)
        ttk.Checkbutton(self.radio_settings,text='Bias-Tee — zasilanie anteny RTL (przy Start)',variable=self.biastee).pack(anchor='w')
        self.ids=[]
        try:
            import sounddevice as sd
            for i,d in enumerate(sd.query_devices()):
                if d['max_input_channels']>=1:self.ids.append(i)
            self.device['values']=[f"{i}: {sd.query_devices(i)['name']}" for i in self.ids]
            if self.ids:self.device.current(0)
        except Exception:pass
        self.note=tk.StringVar(value='ADS-B: pełne dekodowanie wymaga I/Q 2 MS/s. Węższe wejście Malahita można uruchomić jako widmo i wodospad z ostrzeżeniem o niepełnym paśmie.')
        self.note_label=ttk.Label(self.controls,textvariable=self.note,wraplength=1100);self.note_label.pack(anchor='w',pady=5)
        row=ttk.Frame(self.tools);row.pack(fill='x',pady=4)
        for label,fn in [('Otwórz nagranie / AVR',self.open_file),('Wyczyść',self.clear)]:ttk.Button(row,text=label,command=fn).pack(side='left',padx=3)
        self.save=tk.BooleanVar(value=False);ttk.Checkbutton(row,text='Zapis JSONL',variable=self.save).pack(side='left')
        self.status=tk.StringVar(value='Gotowy · przeciągnij mapę, kółko zmienia skalę.')
        self.status_label=ttk.Label(f,textvariable=self.status,wraplength=1100);self.status_label.pack(anchor='w',pady=5)
        pane=ttk.Panedwindow(f,orient='vertical');pane.pack(fill='both',expand=True);self.pane=pane
        pane.bind('<Configure>',lambda e:self.w.after_idle(self.keep_table_rows) if hasattr(self,'tableframe') else None,add='+')
        attribution_label=ttk.Label(f,textvariable=self.attribution,wraplength=1100)
        attribution_label.pack(side='bottom',anchor='w',before=pane)
        from spectrum import Spectrum
        self.spectrum=Spectrum(pane,compact_options=True,monitor=self.health)
        from acars_view import Messages
        self.acars_messages=Messages(pane,self.toggle_spectrum)
        self.vdl2_messages=Messages(pane,self.toggle_spectrum,vdl2.CHANNELS)
        self.spectrum.on_tune=self.tune
        self.spectrum.controls.on_options_changed=lambda:self.w.after_idle(self.layout_panes)
        self.signal_status=tk.StringVar(value='Próbki I/Q: 0 · poprawne ramki ADS-B DF17: 0')
        signal_row=ttk.Frame(f)
        signal_row.pack(fill='x',before=pane)
        signal_label=ttk.Label(signal_row,textvariable=self.signal_status)
        signal_label.pack(side='left')
        from level_meter import LevelMeter
        self.level_meter=LevelMeter(signal_row,self.health)
        def show_level_meter(*_):
            if self.source.get().startswith('Sieć'):self.level_meter.pack_forget()
            else:self.level_meter.pack(side='right',padx=8,before=signal_label)
        self.source.trace_add('write',show_level_meter)
        show_level_meter()
        self.coverage=tk.StringVar();self.partial_adsb=False
        coverage_row=ttk.Frame(f)
        coverage_row.pack(fill='x',before=pane)
        self.coverage_label=ttk.Label(coverage_row,textvariable=self.coverage)
        coverage_row.bind('<Configure>',lambda event:self.coverage_label.configure(wraplength=event.width))
        self.coverage_traces=[(variable,variable.trace_add('write',lambda *a:self.update_coverage())) for variable in (self.source,self.mode,self.vars['rate'])]
        self.spectrum_visible=False
        self.canvas=tk.Canvas(pane,bg='#0d2336',height=390,highlightthickness=0);pane.add(self.canvas,weight=3)
        self.canvas.bind('<Configure>',lambda e:self.draw())
        self.canvas.bind('<ButtonPress-1>',lambda e:setattr(self,'drag',(e.x,e.y,self.center)))
        self.canvas.bind('<B1-Motion>',self.pan)
        self.canvas.bind('<MouseWheel>',lambda e:self.zoom(1.2 if e.delta>0 else 1/1.2))
        self.canvas.bind('<Button-4>',lambda e:self.zoom(1.2));self.canvas.bind('<Button-5>',lambda e:self.zoom(1/1.2))
        bottom=ttk.Frame(pane);pane.add(bottom,weight=1);self.bottom=bottom
        table_bar=ttk.Frame(bottom,style='MapBar.TFrame');table_bar.pack(fill='x')
        ttk.Label(table_bar,text='Samoloty',style='Title.TLabel').pack(side='left',padx=4)
        self.filters_button=ttk.Button(table_bar,text='Filtry ▾',command=self.toggle_filters,style='MapBar.TButton')
        self.filters_button.pack(side='right',padx=4)
        filters=ttk.Frame(bottom);self.filters=filters
        self.table_search=tk.StringVar();self.table_source=tk.StringVar(value='Wszystkie');self.alarms_only=tk.BooleanVar(value=False)
        search_row=ttk.Frame(filters);search_row.pack(fill='x',pady=2)
        ttk.Label(search_row,text='Szukaj samolotu:').pack(side='left')
        search_entry=ttk.Entry(search_row,textvariable=self.table_search,width=10)
        search_entry.pack(side='left',padx=5,fill='x',expand=True)
        filter_row=ttk.Frame(filters);filter_row.pack(fill='x',pady=(0,3))
        ttk.Combobox(filter_row,textvariable=self.table_source,values=['Wszystkie','Lokalne','Sieciowe'],state='readonly',width=12).pack(side='left')
        ttk.Checkbutton(filter_row,text='Tylko alarmy',variable=self.alarms_only).pack(side='left',padx=4)
        ttk.Button(filter_row,text='Wyczyść filtry',command=lambda:(self.table_search.set(''),self.table_source.set('Wszystkie'),self.alarms_only.set(False))).pack(side='left',padx=5)
        tableframe=ttk.Frame(bottom);self.tableframe=tableframe
        tableframe.pack(fill='both',expand=True);tableframe.columnconfigure(0,weight=1);tableframe.rowconfigure(0,weight=1)
        cols=('icao','callsign','lat','lon','alt','speed','age','squawk','alarm','source')
        self.primary_columns=('callsign','icao','alt','speed','age','alarm','source')
        self.table=ttk.Treeview(tableframe,columns=cols,displaycolumns=self.primary_columns,show='headings',height=3,style='Mesh.Treeview')
        for k,label,width in zip(cols,['ICAO / ID','Znak / ID','Lat','Lon','Wys. m','Pręd. km/h','Wiek s','Squawk','Status','Źródło'],[102,125,85,85,85,100,72,80,162,120]):
            self.table.heading(k,text=label,anchor='w');self.table.column(k,width=width,minwidth=44,anchor='w')
        self.show_extra_columns=tk.BooleanVar(value=False)
        self.extra_columns=ttk.Checkbutton(search_row,text='Dodatkowe kolumny',variable=self.show_extra_columns,command=self.toggle_aircraft_columns)
        self.extra_columns.pack(side='right',before=search_entry,padx=5)
        self.table.tag_configure('even',background=palette()['raised'])
        self.table.tag_configure('odd',background=palette()['panel'])
        self.table.tag_configure('emergency',background='#fee2e2',foreground='#991b1b')
        self.table.tag_configure('old_emergency',background='#f1f5f9',foreground='#64748b')
        self.table.grid(row=0,column=0,sticky='nsew');self.table.bind('<<TreeviewSelect>>',self.focus)
        scroll=ttk.Scrollbar(tableframe,command=self.table.yview);scroll.grid(row=0,column=1,sticky='ns');self.table.configure(yscrollcommand=scroll.set)
        horizontal=ttk.Scrollbar(tableframe,orient='horizontal',command=self.table.xview);horizontal.grid(row=1,column=0,sticky='ew')
        self.table.configure(xscrollcommand=horizontal.set)
        from table_layout import FitColumns
        self.column_layout=FitColumns(self.table,heading_font=Font(root=self.w,family='Segoe UI',size=9,weight='bold'))
        self.table_search.trace_add('write',lambda *a:self.filter_aircraft());self.table_source.trace_add('write',lambda *a:self.filter_aircraft())
        self.alarms_only.trace_add('write',lambda *a:self.filter_aircraft())
        self.card=tk.StringVar(value='Wybierz samolot na mapie lub w tabeli, aby zobaczyć szczegóły.')
        self.selected=None;self.hit_targets={}
        self.card_label=ttk.Label(f,textvariable=self.card,wraplength=900,justify='left')
        self.card_label.bind('<Configure>',lambda e:self.card_label.configure(wraplength=e.width))
        self.canvas.bind('<ButtonRelease-1>',self.select_plane)
        from action_cursor import bind_canvas
        bind_canvas(self.canvas, lambda event: not self.picking_area and
                    any(target is not None for target in self.map_target(event)))
        self.log=tk.Text(bottom,height=3)
        def toggle_log():
            if self.log.winfo_manager():self.log.pack_forget()
            else:self.log.pack(fill='x')
        ttk.Button(row,text='Dziennik',command=toggle_log).pack(side='left',padx=3)
        pane.bind('<Configure>',lambda e:pane.after_idle(self.layout_panes))
        self.w.bind('<F11>',lambda e:self.toggle_full())
        self.w.bind('<Escape>',lambda e:self.expand_map(False))
        try:self.land=json.loads((Path(__file__).parent/'map-land.geojson').read_text(encoding='utf-8'))['features']
        except Exception:self.land=[];self.log.insert('end','Brak pliku mapy; siatka współrzędnych nadal działa.\n')
        self.w.protocol('WM_DELETE_WINDOW',self.close);self.poll_id=self.w.after(100,self.poll);self.w.after(50,self.animate)
        self.source_changed()
        from preferences import Preferences,PaneLayout,map_view
        self.layout=PaneLayout(self.pane,upper='Wysokość widma')
        self.preferences=Preferences('aviation',self.w,dict(self.vars,**self.rsp.vars,**{'area_'+k:v for k,v in self.area.items()},**{'waterfall_'+k:v for k,v in self.spectrum.controls.variables.items()},mode=self.mode,source=self.source,map_style=self.map_style,map_labels=self.map_labels,map_trails=self.map_trails,map_airports=self.map_airports,vdl2_filter=self.vdl2_filter),{'device':self.device})
        extra=self.preferences.restore();self.layout.ratios=extra.get('panes',{})
        if self.source.get()=='Stereo I/Q':self.source.set('Malahit / stereo I/Q')
        from user_profiles import Profiles
        self.profiles=Profiles(self.preferences,lambda:bool((self.thread and self.thread.is_alive()) or self.retuner.timer is not None),self.profile_changed)
        from receiver_defaults import Defaults
        self.defaults=Defaults(self.controls,self.preferences,self.profiles.busy,lambda:(self.biastee.set(False),self.profile_changed()),self.spectrum,self.status)
        ttk.Button(self.tool_actions,text='Moje profile',command=self.profiles.open).pack(side='left',padx=3)
        self.center,self.scale=map_view(extra,self.center,self.scale)
        self.spectrum_visible=extra.get('spectrum_visible') is True
        from receiver_layout import Panels
        self.panels=Panels(header,self.controls,self.tools,self.status_label,lambda:self.expand_map(False),receiver_open=False)
        from bias_toggle import bias_toggle
        self.bias_toolbar=bias_toggle(header,self.biastee,busy=lambda:bool(self.thread and self.thread.is_alive()),status=self.status.set)
        self.bias_toolbar.pack(side='left',padx=6)
        from module_layout import Dock
        self.dock=Dock(f,[title,header,self.map_tools],self.controls,[self.tools],self.vars['frequency'],
                       self.mode,self.source,compact_readout=True)
        # Left list like the bands in the Radio window: what to receive and from where, at a glance.
        from side_list import SideList
        modes=tuple(self.mode_picker['values'])
        short={'NDB — identyfikacja AM':'NDB (AM)','VOR — identyfikacja AM':'VOR (AM)','Audio AM / Malahit RX':'Audio AM (Malahit RX)',
               'Malahit / stereo I/Q':'Malahit stereo I/Q'}
        self.side_labels={value:short.get(value,value.removeprefix('Sieć — ')) for value in (*modes,*self.all_sources)}
        self.side_list=SideList(self.dock.body,'Co odbierać',[
            ('Emisja',[(('mode',m),self.side_labels[m]) for m in modes],True),
            ('Odbiornik',[(('source',x),self.side_labels[x]) for x in self.all_sources if not x.startswith('Sieć')],True),
            ('Internet (bez odbiornika)',[(('source',x),self.side_labels[x]) for x in self.all_sources if x.startswith('Sieć')],True),
        ],self.side_pick,width=230,hint='Wybierz emisję i źródło, potem Start.')
        self.side_list.pack(side='left',fill='y',before=self.dock.workspace)
        self.side_list.auto_hide(self.w,blocked=lambda:getattr(self,'full_view',None) is not None and self.full_view.active)
        for variable in (self.mode,self.source):
            self.dock.traces.append((variable,variable.trace_add('write',lambda *_:self.w.after_idle(self.side_sync))))
        self.w.after_idle(self.side_sync)
        from view_layout import FullView
        self.full_view=FullView(f,self.pane,[('Start odbioru',self.start),('Stop odbioru',self.retuner.cancel),
                                           ('Wyjdź · Esc',lambda:self.expand_map(False))],
                                window=self.w,restore=lambda:self.expand_map(False))
        self.full_view.add_readout(self.dock.readout)
        self.full_map_picker=self.add_map_picker(self.full_view.bar)
        self.full_spectrum_button=ttk.Button(self.full_view.bar,command=self.toggle_spectrum,style='MapBar.TButton')
        self.full_table_button=ttk.Button(self.full_view.bar,command=self.toggle_table,style='MapBar.TButton')
        self.dock.traces.extend(self.coverage_traces)
        from frequency_controls import Bar
        self.frequency_bar=Bar(self.spectrum,lambda:float(self.vars['frequency'].get()),self.set_rf_frequency,self.status.set,[self.vars['frequency']],prominent=True)
        self.frequency_bar.pack(fill='x',before=self.spectrum.controls);self.frequency_bar.attach(self.spectrum)
        def planned_scale(*args):
            if self.spectrum.latest is None:
                try:self.spectrum.nominal=(float(self.vars['frequency'].get()),float(self.vars['rate'].get()))
                except ValueError:return
                self.spectrum.draw()
        for variable in (self.vars['frequency'],self.vars['rate']):variable.trace_add('write',planned_scale)
        planned_scale()
        if self.mode.get() in MESSAGE_MODES:self.mode_changed()
        else:self.arrange_panes();self.source_changed()
        self.change_map()
        self.spectrum.controls.poll_preview(self.poll_spectrum,lambda:bool(
            (self.preview is not None or (self.thread and self.thread.is_alive()))
            and self.spectrum.winfo_ismapped() and not self.full_view.plot_paused))
    def sync_tuning_bar(self):
        if not hasattr(self,'frequency_bar'):return
        if self.mode.get().startswith('ADS') or self.mode.get() in MESSAGE_MODES or self.source.get() not in USB_SOURCES:
            self.frequency_bar.pack_forget()
        elif not self.frequency_bar.winfo_manager():
            self.frequency_bar.pack(fill='x',before=self.spectrum.controls)
    def set_rf_frequency(self,hz):
        if self.mode.get() in MESSAGE_MODES:
            self.status.set(f'{self.mode.get()}: odbiór na ustawionych kanałach VHF.');return False
        if self.mode.get().startswith('ADS'):
            self.status.set('ADS-B używa stałego kanału 1090 MHz. NDB/VOR można przestrajać.');return False
        if self.source.get() not in ('RTL-SDR USB','SDRplay USB'):
            self.status.set('Częstotliwość ustaw na zewnętrznym radiu.');return False
        if not (1000 if self.source.get().startswith('SDRplay') else 500000)<=hz<=1766000000:
            raise ValueError('Częstotliwość poza zakresem odbiornika.')
        if (self.live_input and self.thread and self.thread.is_alive() and not self.stop.is_set()
                and self.running_mode==self.mode.get() and self.running_source==self.source.get()):
            offset=round(hz)-float(self.vars_frequency)
            if abs(offset)+6000<=240000*.45:
                self.vars['frequency'].set(str(round(hz)))
                self.beacon_tuning.request(offset)
                self.status.set(f'Nasłuch: {hz/1e6:.6f} MHz')
                return True
        self.vars['frequency'].set(str(round(hz)));self.spectrum.nominal=(hz,float(self.vars['rate'].get()))
        self.spectrum.draw();self.retuner.apply(f'RF {hz/1e6:.6f} MHz');return True
    def profile_changed(self):
        if self.source.get()=='Stereo I/Q':self.source.set('Malahit / stereo I/Q')
        self.mode_changed();self.source_changed();self.change_map()
    def use_public_feed(self):
        if self.thread and self.thread.is_alive():
            self.status.set('Najpierw Stop, aby zmienić źródło danych.');return
        self.mode.set('ADS-B 1090 MHz');self.mode_changed()
        self.source.set('Sieć — ADSB.lol');self.source_changed()
        self.panels.receiver_open=True;self.panels.sync()
        self.status.set('Wybrano ADSB.lol. Ustaw obszar i promień, następnie Start. Lokalny serwer nie jest potrzebny.')
    def center_selected(self):
        a=self.aircraft.rows.get(self.selected)
        if not a or 'lat' not in a or time.time()-a.get('position_time',0)>300:
            self.status.set('Wybierz samolot z pozycją nie starszą niż 5 minut.');return
        self.center=(a['lat'],a['lon']);self.draw()
    def toggle_aircraft_follow(self):
        a=self.aircraft.rows.get(self.selected)
        if self.follow_aircraft.get() and (not a or 'lat' not in a or time.time()-a.get('position_time',0)>300):
            self.follow_aircraft.set(False)
            self.status.set('Wybierz samolot z pozycją nie starszą niż 5 minut.')
        self.draw()
    def open_aircraft_history(self):
        from aircraft_history import show_history
        aircraft=self.aircraft.rows.get(self.selected)
        if not aircraft or not show_history(self.w,aircraft):
            self.status.set('Wybierz samolot z zapisaną pozycją, aby zobaczyć historię.')
    def toggle_spectrum(self):
        self.spectrum_visible=not self.spectrum_visible
        self.arrange_panes()
    def toggle_table(self):
        if self.expanded:self.full_table_visible=not self.full_table_visible
        else:self.table_visible=not self.table_visible
        self.arrange_panes()
    def toggle_filters(self):
        self.layout.capture()
        if self.filters.winfo_manager():self.filters.pack_forget()
        else:self.filters.pack(fill='x',before=self.tableframe)
        self.update_filters_label()
        self.w.after_idle(self.layout_panes)
    def update_filters_label(self):
        active=bool(self.table_search.get().strip() or self.table_source.get()!='Wszystkie' or self.alarms_only.get())
        text='Filtry aktywne' if active else 'Filtry'
        self.filters_button.configure(text=text+(' ▴' if self.filters.winfo_manager() else ' ▾'))
        label='Samoloty · filtr' if active else 'Samoloty'
        for button,opened in ((self.table_button,self.table_visible),(self.full_table_button,self.full_table_visible)):
            button.configure(text=label+(' ▴' if opened else ' ▾'))
    def toggle_aircraft_columns(self):
        columns=self.primary_columns+('squawk','lat','lon') if self.show_extra_columns.get() else self.primary_columns
        self.table.configure(displaycolumns=columns)
        self.column_layout.fit()
    def layout_panes(self):
        from tkinter import ttk
        if self.closed or not hasattr(self,'layout'):return
        panes=self.pane.panes()
        if len(panes)<2:
            self.layout.show_controls()
            return
        self.layout.show_controls('Wysokość mapy' if str(panes[-1])==str(self.canvas)
                                  else 'Wysokość tabeli')
        if self.mode.get() in MESSAGE_MODES:
            height=self.pane.winfo_height()
            controls=sum(widget.winfo_reqheight() for widget in self.spectrum.pack_slaves()
                         if widget is not self.spectrum.canvas)
            is_vdl2=self.mode.get()==vdl2.MODE
            maximum=max(0,height-(260 if is_vdl2 else 205))
            key=('vdl2' if is_vdl2 else 'aviation-messages')+('-options' if self.spectrum.controls.panel.winfo_manager() else '')
            self.layout.apply(key,[.40 if is_vdl2 else .44],minimums=(min(maximum,controls+105),),
                              maximums=(maximum,),
                              required_minimums=(min(max(0,height-80),controls+102),))
            return
        table=self.full_table_visible if self.expanded else self.table_visible
        spectrum=self.spectrum_visible
        if spectrum and table:defaults=[.22,.69] if self.expanded else [.38,.69]
        elif spectrum:defaults=[.18 if self.expanded else .42]
        else:defaults=[.78]
        prefix='full' if self.expanded else 'normal'
        key=f'{prefix}-{spectrum}' if table!=self.expanded else f'{prefix}-map-{int(spectrum)}{int(table)}'
        if table and self.filters.winfo_manager():
            key+='-filters'
            defaults[-1]=.67 if spectrum else .60
        minimums=maximums=required_minimums=()
        if spectrum and str(self.spectrum)==str(self.pane.panes()[0]):
            controls_height=sum(widget.winfo_reqheight() for widget in self.spectrum.pack_slaves()
                                if widget is not self.spectrum.canvas)
            height=self.pane.winfo_height()
            options_open=bool(self.spectrum.controls.panel.winfo_manager())
            # Even after the spectrum was dragged almost shut, bring it back with a usable plot
            # (>130 px; with the options panel open, room for the waterfall as well).
            # Full view keeps the old minimum: there the map has priority.
            plot=102 if self.expanded else (170 if options_open else 135)
            required_minimums=(min(max(0,height-(140 if table else 80)),controls_height+plot),)
            if options_open:key+='-options'
            if table:
                rows_height=int(ttk.Style(self.w).lookup('Treeview','rowheight') or 20)
                # Reserve the table header, scroll bar and at least two data rows.
                table_height=self.bottom.winfo_reqheight()-rows_height
                table_bottom=max(0,height-table_height-6)
                map_height=min(120,max(55,(table_bottom-controls_height)//3))
                spectrum_bottom=max(0,table_bottom-map_height)
                first=max(min(spectrum_bottom,controls_height+135),
                          min(spectrum_bottom,int(height*defaults[0])))
                minimums=(min(spectrum_bottom,controls_height+135),min(table_bottom,first+map_height))
                maximums=(spectrum_bottom,table_bottom)
            else:
                reserve=min(150,height//3)
                # Full view is about the map: a lower spectrum floor leaves it about two thirds of the window.
                minimums=(min(max(0,height-reserve),controls_height+(120 if self.expanded else 160)),)
        self.layout.apply(key,defaults,minimums=minimums,maximums=maximums,
                          required_minimums=required_minimums)
        if table:self.keep_table_rows()
    def keep_table_rows(self,rows=3):
        """UX53-r43: the aircraft table under the map keeps room for a few rows (it used to be
        squeezed to its heading on a 1080p screen with large fonts)."""
        import tkinter as tk
        from tkinter import ttk
        try:
            panes=[str(p) for p in self.pane.panes()]
            if str(self.bottom) not in panes or panes.index(str(self.bottom))==0:return
            index=panes.index(str(self.bottom))-1
            height=self.pane.winfo_height()
            if height<=100:return
            row=int(ttk.Style(self.w).lookup(str(self.table.cget('style')) or 'Treeview','rowheight') or 0) or 20
            chrome=sum(w.winfo_reqheight() for w in self.bottom.pack_slaves() if w is not self.tableframe)
            need=chrome+row*(rows+1)+22                     # bar (+ filters), heading, rows, scroll bar
            floor=(self.pane.sashpos(index-1) if index else 0)+120   # the map keeps at least 120 px
            limit=max(floor,height-need)
            if self.pane.sashpos(index)>limit:self.pane.sashpos(index,limit)
        except tk.TclError:pass
    def arrange_panes(self):
        if hasattr(self,'layout'):self.layout.capture()
        if self.mode.get() in MESSAGE_MODES:
            messages=self.vdl2_messages if self.mode.get()==vdl2.MODE else self.acars_messages
            if self.expanded and self.expanded_target=='spectrum':panes=[(self.spectrum,1)]
            elif self.expanded or not self.spectrum_visible:panes=[(messages,1)]
            else:panes=[(self.spectrum,1),(messages,2)]
        elif not self.expanded or self.expanded_target=='map':
            table=self.full_table_visible if self.expanded else self.table_visible
            panes=([(self.spectrum,1)] if self.spectrum_visible else [])+[(self.canvas,3)]
            if table:panes.append((self.bottom,1))
        else:
            panes=[(self.spectrum if self.expanded_target=='spectrum' else self.bottom,1)]
        wanted={str(widget) for widget,_ in panes}
        previous=self.pane.panes()
        for child in previous:
            if str(child) not in wanted:self.pane.forget(child)
        for index,(widget,weight) in enumerate(panes):
            current=self.pane.panes()
            if index>=len(current):self.pane.add(widget,weight=weight)
            elif str(current[index])!=str(widget):
                self.pane.insert(index,widget,weight=weight)
        self.update_filters_label()
        for button in (self.spectrum_button,self.full_spectrum_button,self.acars_messages.spectrum_button):
            button.configure(text='Widmo ▴' if self.spectrum_visible else 'Widmo ▾')
        button=self.acars_messages.spectrum_button
        if self.expanded:button.pack_forget()
        elif not button.winfo_manager():button.pack(side='right',padx=4)
        if self.mode.get()==vdl2.MODE:
            self.expand_table_button.pack_forget()
            self.vdl2_spectrum_button.configure(text='Zwiń widmo' if self.spectrum_visible else 'Pokaż widmo')
            self.vdl2_spectrum_button.pack(side='left',padx=3)
            if not self.expanded:self.vdl2_filter_controls.pack(side='left',padx=4)
            else:self.vdl2_filter_controls.pack_forget()
        else:
            self.vdl2_spectrum_button.pack_forget()
            self.vdl2_filter_controls.pack_forget()
            if not self.expand_table_button.winfo_manager():self.expand_table_button.pack(side='left',padx=3)
        self.dock.set_full(self.expanded or self.mode.get()==vdl2.MODE)
        if len(panes)>1 and panes[0][0] is self.spectrum and str(self.spectrum) not in previous:
            self.pane.update_idletasks()
        self.w.after_idle(self.layout_panes)
    def toggle_full(self):
        self.expand_map(not self.expanded,'table' if self.mode.get() in MESSAGE_MODES else 'map')

    def expand_map(self,value,target='map'):
        value=bool(value)
        if value==self.expanded and (not value or target==self.expanded_target):return
        if not value:self.full_view.set(False)
        if not self.expanded:self.full_table_visible=False
        self.expanded_target=target
        self.expanded=value
        for control in (self.full_map_picker,self.full_spectrum_button,self.full_table_button):
            if value and target=='map':control.pack(side='left',padx=3)
            else:control.pack_forget()
        self.panels.set_full(value)
        self.arrange_panes()
        self.expand_button.configure(text='Przywróć widok · Esc' if value else self.expand_caption())
        if value:self.full_view.set(True)
        if value and target=='table' and self.mode.get() not in MESSAGE_MODES:
            self.card_label.pack(side='bottom',fill='x',pady=(4,2),before=self.pane)
        else:self.card_label.pack_forget()
        self.w.attributes('-fullscreen',value)
        self.w.after_idle(self.layout_panes)

    def expand_caption(self):
        return 'Powiększ tabelę · F11' if self.mode.get() in MESSAGE_MODES else 'Powiększ mapę · F11'

    def area_from_map(self):
        self.area['lat'].set(f'{self.center[0]:.6f}');self.area['lon'].set(f'{self.center[1]:.6f}')
        self.area_hint.set('Wybrano środek mapy. Ustaw promień w km i naciśnij Start (podczas odbioru: Stop → Start).')
    def tune(self,hz):
        if self.mode.get() in MESSAGE_MODES:
            self.status.set(f'{self.mode.get()}: widmo pokazuje wspólne pasmo odbieranych kanałów.');return
        if self.mode.get().startswith('ADS'):
            self.status.set('ADS-B: stały kanał 1090 MHz. Opcje widma i wodospadu zmieniają podgląd.');return
        if self.source.get() not in ('RTL-SDR USB','SDRplay USB'):
            self.status.set('Strojenie RF kliknięciem wymaga RTL-SDR; inne źródło ustaw na radiu.');return
        center=self.spectrum.latest[2]['frequency'] if self.spectrum.latest else float(self.vars['frequency'].get())
        self.set_rf_frequency(center+hz)
    def choose_area(self):
        self.picking_area=True;self.canvas.configure(cursor='crosshair')
        self.area_hint.set('Kliknij miejsce na mapie, wokół którego chcesz pobierać samoloty. Następnie ustaw promień i Start.')
    def location_at(self,x,y):
        w,h=self.canvas.winfo_width(),self.canvas.winfo_height()
        if self.map_style.get().startswith('OpenStreetMap'):
            from map_tiles import world,location,zoom
            z=zoom(self.scale);ox,oy=world(*self.center,z)
            return location(ox+x-w/2,oy+y-h/2,z)
        return max(-90,min(90,self.center[0]-(y-h/2)/self.scale)),(self.center[1]+(x-w/2)/self.scale+180)%360-180
    def update_coverage(self):
        if not hasattr(self,'coverage'):return
        try:rate=int(self.vars['rate'].get())
        except ValueError:rate=0
        audio=self.source.get()=='Audio AM / Malahit RX'
        partial=self.mode.get().startswith('ADS') and not self.source.get().startswith('Sieć') and (audio or rate!=2000000)
        self.coverage.set(f'Niepełne wejście ADS-B: {rate/1000:g} kS/s'+(' audio' if audio else ' I/Q')+'. Możesz uruchomić widmo i wodospad; wejście nie obejmuje pełnego kanału. Dekodowanie ADS-B wymaga I/Q 2 MS/s i pozostaje wyłączone.' if partial else '')
        if partial:self.coverage_label.pack(fill='x')
        else:self.coverage_label.pack_forget()

    def side_pick(self,key):
        kind,value=key
        if self.thread and self.thread.is_alive():
            self.status.set('Zatrzymaj odbiór (Stop), a potem wybierz inną emisję lub źródło.');self.side_sync();return
        if kind=='mode':
            self.mode.set(value);self.mode_changed()
        else:
            allowed=tuple(self.source_picker['values'])
            if value not in allowed:
                self.status.set(f'{self.mode.get()} działa tylko z: {", ".join(allowed)}.');self.side_sync();return
            self.source.set(value);self.source_changed()
        self.side_sync()
    def side_sync(self):
        if not hasattr(self,'side_list'):return
        # Two rows are "current": the emission and the source; selection shows the emission,
        # the source row carries a marker in its text.
        for key,item in self.side_list.items.items():
            kind,value=key
            label=self.side_labels.get(value,value)
            current=(self.mode.get() if kind=='mode' else self.source.get())==value
            self.side_list.tree.item(item,text=('● ' if current else '   ')+label)
        self.side_list.mark(('mode',self.mode.get()))
    def source_changed(self,event=None):
        if self.thread and self.thread.is_alive():
            self.source.set(self.running_source);return
        from aircraft_feed import PROVIDERS
        provider=self.source.get().removeprefix('Sieć — ')
        network=self.source.get().startswith('Sieć — ')
        if not network and self.mode.get().startswith('ADS'):
            if self.source.get() in ('RTL-SDR USB','SDRplay USB'):self.vars['rate'].set('2000000')
            elif self.vars['rate'].get()=='2000000':self.vars['rate'].set('48000' if self.source.get()=='Audio AM / Malahit RX' else '192000')
        self.update_coverage()
        self.sync_tuning_bar()
        if network:
            self.spectrum.latest=None
            self.spectrum.config_key=None
            self.spectrum.info.set('Źródło sieciowe dostarcza pozycje, bez próbek do widma.')
            self.spectrum.draw()
        elif self.spectrum.latest is None:
            self.spectrum.info.set('Uruchom lokalny odbiór lub otwórz nagranie I/Q, aby zobaczyć sygnał.')
        self.network_settings.pack_forget();self.area_settings.pack_forget();self.radio_settings.pack_forget()
        if network:
            self.network_settings.pack(fill='x',pady=4,before=self.note_label)
            self.area_settings.pack(fill='x',before=self.note_label)
        else:self.radio_settings.pack(fill='x',before=self.note_label)
        self.url_entry.configure(state='normal' if provider=='aircraft.json' else 'disabled')
        self.attribution.set(PROVIDERS[provider][1] if provider in PROVIDERS else ('Źródło: własny aircraft.json' if provider=='aircraft.json' else 'Źródło: lokalny odbiornik / nagranie'))
        if provider=='OGN':
            from ogn_feed import ATTRIBUTION
            self.attribution.set(ATTRIBUTION)
        if provider=='aircraft.json':
            self.area_hint.set('Własny aircraft.json wymaga działającego serwera pod podanym adresem. Dane bez serwera: wybierz Sieć — ADSB.lol / ADSB.fi / OGN.')
        else:
            self.area_hint.set('Obszar: Wybierz na mapie lub Środek mapy → obszar, ustaw promień w km, potem Start. Zmiany: Stop → Start.')
    def mode_changed(self,event=None):
        if self.thread and self.thread.is_alive():
            self.mode.set(self.running_mode);return
        if self.expanded:self.expand_map(False)
        mode=self.mode.get()
        messages=mode in MESSAGE_MODES
        was_messages=tuple(self.source_picker['values']) in (USB_SOURCES,USB_SOURCES[:1])
        sources=USB_SOURCES[:1] if mode==vdl2.MODE else USB_SOURCES
        if messages and not was_messages:
            self.previous_source=self.source.get()
        if messages and self.source.get() not in sources:self.source.set(sources[0])
        elif was_messages and not messages and self.previous_source is not None:
            self.source.set(self.previous_source);self.previous_source=None
        self.source_picker.configure(values=sources if messages else self.all_sources)
        for key in ('frequency','rate','tone'):
            self.radio_entries[key].configure(state='disabled' if messages else 'normal')
        if messages:
            self.map_tools.pack_forget()
            frequency,rate=(vdl2.CENTER,vdl2.RATE) if mode==vdl2.MODE else (ACARS_CENTER,ACARS_RATE)
            self.vars['frequency'].set(str(frequency));self.vars['rate'].set(str(rate))
            self.note.set('VDL2: cztery kanały równocześnie. Filtr VDL2 u góry ustala dopuszczalną odchyłkę. Aby go zmienić w trakcie odbioru, użyj Stop i Start. Korekcja PPM tunera jest osobnym ustawieniem.' if mode==vdl2.MODE else 'ACARS VHF: pięć kanałów odbieranych równocześnie. Tabela pokazuje ramki z poprawnym CRC.')
        else:
            if not self.map_tools.winfo_manager():self.map_tools.pack(fill='x',before=self.dock.body)
            ads=self.mode.get().startswith('ADS')
            self.vars['frequency'].set('1090000000' if ads else ('350000' if self.mode.get().startswith('NDB') else '113000000'))
            self.vars['rate'].set(('2000000' if self.source.get() in USB_SOURCES else ('48000' if self.source.get()=='Audio AM / Malahit RX' else '192000')) if ads else '48000')
            self.note.set('ADS-B: pełne dekodowanie DF17 wymaga I/Q 2 MS/s. Źródło sieciowe wybierz z listy urządzeń.' if ads else 'NDB/VOR: eksperymentalny odczyt Morse’a z AM; wybierz lokalną częstotliwość i ton 400/1020 Hz. Domyślna częstotliwość jest przykładem. ID nie wyznacza pozycji ani radialu VOR. RTL-SDR Blog V4: NDB od 150 kHz – poniżej 500 kHz eksperymentalnie (poza specyfikacją V4, potrzebna długa antena).')
        self.source_changed()
        self.expand_button.configure(text=self.expand_caption())
        self.clear()
        self.arrange_panes()
        self.w.after_cancel(self.poll_id)
        self.poll_id=self.w.after(40 if mode==vdl2.MODE else 100,self.poll)
    def home(self):
        self.follow_aircraft.set(False)
        self.center=(52.,19.);self.scale=max(10,min(self.canvas.winfo_width()/12,self.canvas.winfo_height()/8)*.85);self.draw()
    def add_map_picker(self, bar):
        from tkinter import ttk
        picker=ttk.Combobox(bar,textvariable=self.map_style,values=('Mapa offline','OpenStreetMap — internet'),
                            state='readonly',width=23)
        picker.bind('<<ComboboxSelected>>',self.change_map)
        return picker

    def change_map(self,event=None):
        if self.map_style.get().startswith('OpenStreetMap') and self.tiles is None:
            from map_tiles import Tiles
            self.tiles=Tiles()
        elif self.tiles:self.tiles.wanted.clear()
        self.map_signature=None;self.draw()
    def zoom(self,factor):self.scale=max(.5,min(250000,self.scale*factor));self.draw()
    def pan(self,e):
        if self.drag:
            if abs(e.x-self.drag[0])+abs(e.y-self.drag[1])<=8:return
            self.follow_aircraft.set(False)
            if self.map_style.get().startswith('OpenStreetMap'):
                from map_tiles import world,location,zoom
                x,y,center=self.drag;z=zoom(self.scale);ox,oy=world(*center,z)
                self.center=location(ox-(e.x-x),oy-(e.y-y),z);self.draw();return
            x,y,(lat,lon)=self.drag;self.center=(max(-85,min(85,lat+(e.y-y)/self.scale)),(lon-(e.x-x)/self.scale+180)%360-180);self.draw()
    def xy(self,lat,lon):
        h,w=self.canvas.winfo_height(),self.canvas.winfo_width();cy,cx=self.center
        if self.map_style.get().startswith('OpenStreetMap'):
            from map_tiles import world,zoom
            z=zoom(self.scale);ox,oy=world(cy,cx,z);px,py=world(lat,lon,z);span=256*2**z
            return w/2+(px-ox+span/2)%span-span/2,h/2+py-oy
        return w/2+(lon-cx)*self.scale,h/2-(lat-cy)*self.scale
    def draw(self):
        if self.closed:return
        now=time.time()
        visible=list(self.visible_aircraft(now))
        if self.follow_aircraft.get():
            plane=next((a for a in visible if a['icao']==self.selected),None)
            if plane and 'lat' in plane and -5<=now-plane.get('position_time',0)<=300:
                self.center=(plane['lat'],plane['lon'])
            else:self.follow_aircraft.set(False)
        c=self.canvas;w,h=c.winfo_width(),c.winfo_height()
        online=self.map_style.get().startswith('OpenStreetMap')
        colors=palette()
        light=colors is LIGHT
        land,grid,labels=('#eef2e7','#98b7ba','#426269') if light else ('#20394c','#36546b','#b4cbd5')
        if online and self.tiles and self.tiles.update(self.tk):self.map_signature=None
        airports_visible=self.map_airports.get() and self.scale>=65
        if not airports_visible:self.selected_airport=None
        signature=(w,h,self.center,self.scale,online,airports_visible,light)
        changed=signature!=getattr(self,'map_signature',None);self.map_signature=signature
        if changed:c.configure(background='#cde7eb' if light else '#0d2336')
        c.delete('all' if changed else 'aircraft')
        for lat in (range(-90,91,10) if changed else ()):
            x,y=self.xy(lat,0);c.create_line(0,y,w,y,fill=grid);c.create_text(25,y,text=str(lat)+'°',fill=labels)
        for lon in (range(-180,181,10) if changed else ()):
            x,y=self.xy(0,lon);c.create_line(x,0,x,h,fill=grid);c.create_text(x,12,text=str(lon)+'°',fill=labels)
        for feature in (self.land if changed else ()):
            g=feature['geometry'];polys=g['coordinates'] if g['type']=='MultiPolygon' else [g['coordinates']]
            for poly in polys:
                coords=[self.xy(lat,lon) for lon,lat in poly[0]]
                xs=[p[0] for p in coords];ys=[p[1] for p in coords]
                if max(xs)<0 or min(xs)>w or max(ys)<0 or min(ys)>h:continue
                c.create_polygon(coords,fill=land,outline=grid)
        if online and changed and self.tiles:self.tiles.draw(c,self.center,self.scale)
        if not online and changed:
            from offline_details import draw as draw_offline_details
            draw_offline_details(c,self.xy,w,h,light=light)
        if changed and airports_visible:
            from offline_details import data
            from aircraft_map import draw_airports
            draw_airports(c,(data() or {}).get('airports',()),self.xy,w,h,online or light)
        self.hit_targets={}
        from aircraft_map import draw_aircraft
        self.hit_targets=draw_aircraft(c,visible,self.xy,now,self.selected,online or light,self.map_labels.get(),self.map_trails.get())
        local='pomarańczowe' if online or light else 'żółte'
        c.create_rectangle(0,h-25,w,h,fill=colors['panel'],outline='',tags='aircraft')
        if online:
            c.create_text(10,h-12,anchor='w',text='© OpenStreetMap contributors · openstreetmap.org/copyright',fill=colors['muted'],tags='aircraft')
            if self.tiles and self.tiles.wanted-self.tiles.images.keys():
                message='Ponawiam pobieranie mapy' if self.tiles.error else 'Wczytuję mapę'
                if w>680:c.create_text(w-10,h-12,anchor='e',text=message,fill=colors['muted'],tags='aircraft')
            elif w>850:
                c.create_text(w-10,h-12,anchor='e',text='Pomarańczowe: lokalne · niebieskie: sieć',fill=colors['muted'],tags='aircraft')
        else:
            c.create_text(10,h-12,anchor='w',text=f'Mapa offline · {local}: lokalne · niebieskie: sieć',fill=colors['muted'],tags='aircraft')
        card=self.card.get() if self.selected in self.aircraft.rows else ''
        if self.selected_airport is not None:
            airport=self.selected_airport
            card=f"{airport['name']} · ICAO {airport['icao']}\nDane lotnisk: Natural Earth"
        if card:
            text=c.create_text(20,18,anchor='nw',text=card,width=max(100,min(620,w-40)),fill=colors['text'],font=('Segoe UI',9),tags='aircraft')
            box=c.bbox(text)
            if box:
                background=c.create_rectangle(box[0]-8,box[1]-6,box[2]+8,box[3]+6,fill=colors['panel'],outline=colors['accent'],width=2,tags='aircraft');c.tag_lower(background,text)
    def animate(self):
        if self.closed:return
        started=time.monotonic()
        if self.canvas.winfo_ismapped():self.draw()
        self.w.after(max(250,int((time.monotonic()-started)*3000)),self.animate)
    def map_target(self,e):
        tags=[tag for item in reversed(self.canvas.find_overlapping(e.x,e.y,e.x,e.y)) for tag in self.canvas.gettags(item)]
        clicked=next((tag.removeprefix('aircraft-id:') for tag in tags if tag.startswith('aircraft-id:')),None)
        airport=next((int(tag.removeprefix('airport-id:')) for tag in tags if tag.startswith('airport-id:')),None)
        if clicked is None and airport is not None:
            return None,airport
        if clicked is not None:
            return (clicked if clicked in self.hit_targets else None),None
        distance,nearest=min((((x-e.x)**2+(y-e.y)**2,key) for key,(x,y,*_) in self.hit_targets.items()),
                             default=(400,None),key=lambda target:target[0])
        return (nearest if distance<400 else None),None
    def select_plane(self,e):
        if self.drag and abs(e.x-self.drag[0])+abs(e.y-self.drag[1])>8:return
        if self.picking_area:
            lat,lon=self.location_at(e.x,e.y)
            self.area['lat'].set(f'{lat:.6f}');self.area['lon'].set(f'{lon:.6f}')
            self.picking_area=False;self.canvas.configure(cursor='')
            self.area_hint.set(f'Wybrany środek: {lat:.5f}°, {lon:.5f}°. Ustaw promień i Start (podczas odbioru: Stop → Start).')
            return
        nearest,airport_index=self.map_target(e)
        self.selected_airport=None
        if airport_index is not None:
            from offline_details import data
            self.selected_airport=data()['airports'][airport_index]
            self.selected=None
            self.follow_aircraft.set(False)
            self.table.selection_remove(*self.table.selection())
            self.draw()
            return
        if nearest is not None:
            if nearest!=self.selected:self.follow_aircraft.set(False)
            self.selected=nearest;self.update_card()
            if self.table.exists(nearest):self.table.selection_set(nearest);self.table.see(nearest)
            self.draw()
        else:self.selected=None;self.follow_aircraft.set(False);self.card.set('Wybierz samolot na mapie lub w tabeli, aby zobaczyć szczegóły.');self.draw()
    def update_card(self):
        a=self.aircraft.rows.get(self.selected)
        if not a:return
        def v(k,unit=''):return f"{a[k]:.1f}{unit}" if isinstance(a.get(k),(int,float)) else '—'
        age=max(0,time.time()-a['position_time']) if 'position_time' in a else None
        value=f"{a.get('callsign') or a['icao']} · ICAO {a['icao']} · {a.get('source','lokalny')}\nWysokość: {v('altitude_m',' m')} · prędkość: {v('speed_kmh',' km/h')} · kierunek: {v('track_deg','°')} · wiek pozycji: {age:.0f} s" if age is not None else f"{a['icao']} · brak pozycji · {a.get('source','lokalny')}"
        metadata=[label+': '+str(a[key]) for key,label in [('registration','Rejestracja'),('aircraft_type','Typ'),('description','Model'),('squawk','Kod transpondera')] if a.get(key)]
        if metadata:value+='\n'+' · '.join(metadata)
        from aircraft_alerts import status
        alarm,active,stale=status(a)
        if alarm:value+='\n'+alarm+(' · dane starsze niż 120 s' if stale else '')
        if self.card.get()!=value:self.card.set(value)
    def focus(self,e=None):
        ids=self.table.selection()
        if ids and ids[0] in self.aircraft.rows:
            self.selected_airport=None
            if ids[0]!=self.selected:self.follow_aircraft.set(False)
            self.selected=ids[0];self.update_card()
            self.draw()
    def visible_aircraft(self,now):
        from aircraft_alerts import status
        words=self.table_search.get().casefold().split()
        source=self.table_source.get()
        alarms_only=self.alarms_only.get()
        for key,a in self.aircraft.rows.items():
            network=str(a.get('source','')).startswith('Sieć')
            searchable=' '.join(str(value) for value in (key,a.get('callsign',''),a.get('registration',''),a.get('source',''))).casefold()
            if (now-a['time']<=600 and (source=='Wszystkie' or network==(source=='Sieciowe'))
                    and all(word in searchable for word in words) and (not alarms_only or status(a,now)[1])):
                yield a
    def filter_aircraft(self):
        self.update_filters_label()
        self.refresh_aircraft_table(time.time())
        self.draw()
    def clear(self):
        self.stop.set();self.generation+=1;self.aircraft=Aircraft();self.selected=None;self.follow_aircraft.set(False);self.table.delete(*self.table.get_children());self.log.delete('1.0','end');self.draw()
        self.acars_messages.clear()
        self.vdl2_messages.clear()
    def emit(self,kind,data,generation):
        try:self.q.put_nowait((generation,kind,data))
        except queue.Full:pass
    def poll(self):
        if self.closed:return
        from receiver_controls import sync_controls
        sync_controls(self.w,self.thread,self.stop)
        picker_state='disabled' if self.thread and self.thread.is_alive() else 'readonly'
        self.mode_picker.configure(state=picker_state)
        self.source_picker.configure(state=picker_state)
        if self.mode.get()==vdl2.MODE:self.vdl2_filter_picker.configure(state=picker_state)
        running=bool(self.thread and self.thread.is_alive() and not self.stop.is_set())
        fresh=self.sample_count and time.monotonic()-self.sample_at<2
        stage='napływają' if running and fresh else ('oczekiwanie / brak nowych' if running else 'zatrzymane')
        mode=self.mode.get()
        if mode==ACARS_MODE:
            self.signal_status.set(f'Próbki: {stage} ({self.sample_count:,}) · ramki ACARS z CRC OK: {self.acars_messages.count}')
        elif self.source.get().startswith('Sieć'):
            self.signal_status.set(f'Źródło sieciowe · pozycje: {len(self.aircraft.rows)} · bez lokalnego dekodowania RF')
        elif self.mode.get().startswith('ADS') and self.partial_adsb:
            self.signal_status.set(f'Podgląd niepełnego wejścia: {stage} ({self.sample_count:,}) · dekodowanie ADS-B wyłączone · brak pełnego I/Q 2 MS/s')
        elif self.mode.get().startswith('ADS'):
            self.signal_status.set(f'Próbki I/Q: {stage} ({self.sample_count:,}) · poprawne ramki ADS-B DF17: {self.packet_count} · samoloty: {len(self.aircraft.rows)}')
        elif mode!=vdl2.MODE:self.signal_status.set(f'Próbki: {stage} ({self.sample_count:,}) · analiza tonu {self.vars["tone"].get()} Hz co 20 s · odczyt ID w statusie / dzienniku')
        for _ in range(300):
            try:g,kind,data=self.q.get_nowait()
            except queue.Empty:break
            if g!=self.generation:continue
            if kind=='packet':self.aircraft.feed(data)
            elif kind=='acars':self.acars_messages.add(data)
            elif kind=='vdl2':self.vdl2_messages.add(data)
            elif kind=='beacon':
                self.log.insert('end',str(data)+'\n');self.log.see('end')
                self.status.set(f"Odczyt ID: {data['id']} · niepotwierdzony, porównaj z identyfikatorem stacji" if data.get('id') else 'Brak czytelnego identyfikatora. Sprawdź częstotliwość stacji, ton ID i poziom sygnału; szum nie jest poprawnym odczytem.')
            elif kind=='ogn_status':self.status.set(data);self.signal_status.set(data)
            elif kind=='network_status':
                self.network_count=data['count']
                self.signal_status.set(f"Internet: {data['source']} · {data['count']} samolotów · aktualizacja {data['updated']} · lokalne ramki ADS-B: 0")
                self.status.set(f"Pobrano {data['count']} samolotów · następne pobranie za {data['interval']:g} s")
            else:self.log.insert('end',str(data)+'\n');self.log.see('end');self.status.set(str(data))
            if self.save.get():
                try:
                    self.output.mkdir(parents=True,exist_ok=True)
                    with (self.output/'aviation.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps({'kind':kind,'data':data},ensure_ascii=False)+'\n')
                except OSError:self.save.set(False);self.status.set('Nie udało się zapisać JSONL; zapis wyłączony.')
        if mode not in MESSAGE_MODES:
            self.refresh_aircraft_table(time.time())
            self.draw();self.update_card()
        if mode==vdl2.MODE:
            caption=f'Próbki I/Q: {stage} · ramki VDL2: {self.vdl2_messages.count}'
            if self.signal_status.get()!=caption:self.signal_status.set(caption)
        self.poll_id=self.w.after(40 if mode==vdl2.MODE else 500,self.poll)
        self.health_text.set('Źródło sieciowe — brak lokalnych próbek RF.\n'+self.status.get() if self.source.get().startswith('Sieć') else self.health.summary())
    def poll_spectrum(self):
        if self.closed or not self.spectrum.winfo_viewable() or self.full_view.plot_paused:return False
        with self.preview_lock:preview=self.preview;self.preview=None
        if preview is None:return False
        self.spectrum.update_signal(*preview,paced=True)
        return True
    def refresh_aircraft_table(self,now):
        from aircraft_alerts import status
        wanted=set()
        for index,a in enumerate(self.visible_aircraft(now)):
            key=a['icao'];wanted.add(key)
            fmt=lambda k:round(a[k],2) if k in a else ''
            alarm,active,stale=status(a,now);tags=('emergency',) if active else ('old_emergency',) if stale else ('odd' if index%2 else 'even',)
            values=(key,a.get('callsign',''),fmt('lat'),fmt('lon'),fmt('altitude_m'),fmt('speed_kmh'),int(now-a['position_time']) if 'position_time' in a else 'brak pozycji',a.get('squawk',''),alarm,a.get('source','lokalny'))
            if self.table.exists(key):self.table.item(key,values=values,tags=tags)
            else:self.table.insert('','end',iid=key,values=values,tags=tags)
        for key in self.table.get_children():
            if key not in wanted:self.table.delete(key)
        if self.selected is not None and self.selected not in wanted:
            self.selected=None
            self.follow_aircraft.set(False)
            self.card.set('Wybierz samolot na mapie lub w tabeli, aby zobaczyć szczegóły.')
    def uses_tuner(self):
        """UX53-r43: internet aircraft sources (ADSB.lol, ADSB.fi, OGN, aircraft.json) do not use the
        receiver, so other views may start while they run (and do not stop them)."""
        source=getattr(self,'running_source',None) or self.source.get()
        return not str(source).startswith('Sieć')
    def run(self,fn):
        from tkinter import messagebox
        if self.thread and self.thread.is_alive():messagebox.showinfo('Odbiór','Najpierw zatrzymaj odbiór.',parent=self.w);return
        self.tone=1020
        if self.mode.get().startswith(('NDB','VOR')):
            try:self.tone=int(self.vars['tone'].get())
            except ValueError:messagebox.showerror('Ton','Wpisz 400 lub 1020 Hz.',parent=self.w);return
            if self.tone not in (400,1020):messagebox.showerror('Ton','Wybierz 400 lub 1020 Hz.',parent=self.w);return
        self.vars_frequency=self.vars['frequency'].get()
        if getattr(self,'center_shift',0):
            self.vars_frequency=str(float(self.vars_frequency)+self.center_shift)   # the real tuner centre
        self.beacon_tuning.clear()
        self.running_mode=self.mode.get();self.running_source=self.source.get();self.stop.clear();g=self.generation
        self.sample_count=0;self.packet_count=0;self.sample_at=0
        with self.preview_lock:self.preview=None;self.preview_at=0
        self.health.reset()
        def worker():
            message=None
            try:message=fn(g)
            except Exception as e:
                self.health.failure(e)
                from diagnostics import write_error
                try:report=write_error('aviation',e);self.emit('log',f'{e}\nRaport: {report}',g)
                except OSError:self.emit('log',f'{e}\nNie udało się zapisać raportu.',g)
            finally:self.stop.set();self.emit('log',message or 'Odbiór zakończony.',g)
        self.thread=threading.Thread(target=worker,daemon=True);self.thread.start()
    def processor(self,g,rate,iq):
        ads=self.running_mode.startswith('ADS');ppm=PPM();buffer=[];length=0;base=time.time()
        acars=self.running_mode==ACARS_MODE
        vdl=self.running_mode==vdl2.MODE
        if acars:
            from acars import DEFAULT_CHANNELS,Decoder,Receiver
            def report(message):self.emit('acars',dict(message,time=time.time()),g)
            decoder=Receiver(ACARS_CENTER,rate,DEFAULT_CHANNELS,report) if iq else Decoder(report)
        tone=self.tone
        offset=-float(getattr(self,'center_shift',0))
        decode_ads=ads and iq and rate==2000000
        self.partial_adsb=ads and not decode_ads
        if self.partial_adsb:self.emit('log','Podgląd uruchomiony: wejście nie obejmuje pełnego kanału ADS-B. Dekodowanie ADS-B wyłączone; wymagane I/Q 2 MS/s.',g)
        def block(z):
            nonlocal length,buffer,offset
            if not (ads or acars or vdl) and iq:
                requested=self.beacon_tuning.take()
                if requested is not None and requested!=offset:
                    offset=requested;buffer=[];length=0
            self.health.feed(z)
            self.sample_count+=len(z)
            self.sample_at=time.monotonic()
            now=time.monotonic()
            if now-self.preview_at>=1/PREVIEW_INPUT_HZ:
                self.preview_at=now
                if vdl:
                    c={'frequency':vdl2.CENTER,'offset':0,'bw':0}
                elif acars:
                    c={'frequency':ACARS_CENTER if iq else 0,'offset':0,'bw':0}
                else:
                    c={'frequency':1090000000 if ads else float(self.vars_frequency),'offset':offset,'bw':rate if ads else 12000}
                with self.preview_lock:self.preview=(np.asarray(z[:16384]).copy(),rate,c)
            if acars:
                decoder.feed(z)
            elif decode_ads:
                for raw,t in ppm.feed(z):
                    self.packet_count+=1;self.emit('packet',packet(raw,base+t),g)
            elif not (ads or vdl):
                buffer.append(z);length+=len(z)
                if length>=rate*20:
                    a=np.concatenate(buffer);buffer=[];length=0
                    result=beacon_id(beacon_audio(a,rate,iq,offset),tone=tone)
                    self.emit('beacon',result,g)
        def finish():
            if acars:decoder.finish()
            elif not ads and buffer:self.emit('beacon',beacon_id(beacon_audio(np.concatenate(buffer),rate,iq,offset),tone=tone),g)
        block.finish=finish
        return block
    def start(self):
        self.center_shift=0
        if not getattr(self,'receiver_available',lambda:True)():
            self.status.set('Zatrzymaj odbiór w pozostałych oknach, także skaner KF.');return
        self.live_input=True
        from tkinter import messagebox
        if self.thread and self.thread.is_alive():return
        if self.source.get().startswith('Sieć — '):
            if not self.mode.get().startswith('ADS'):
                messagebox.showerror('Źródło','Źródło sieciowe jest dostępne w trybie ADS-B.',parent=self.w);return
            from aircraft_feed import PROVIDERS,area_url,retry_delay
            provider=self.source.get().removeprefix('Sieć — ')
            try:
                interval=float(self.area['interval'].get())
                if not 5<=interval<=300:raise ValueError('Odświeżanie: 5…300 sekund.')
                if provider=='OGN':
                    lat,lon,radius=(float(self.area[k].get()) for k in ('lat','lon','radius'))
                    area_url('ADSB.lol',lat,lon,radius)
                url=area_url(provider,*(self.area[k].get() for k in ('lat','lon','radius'))) if provider in PROVIDERS else self.feed_url.get().strip()
                from urllib.parse import urlparse
                p=urlparse(url)
                if provider!='OGN' and (p.scheme not in ('http','https') or not p.hostname or p.username or p.password):raise ValueError('Podaj URL HTTP/HTTPS bez danych logowania.')
            except (ValueError,KeyError) as exc:
                messagebox.showerror('Źródło',str(exc),parent=self.w);return
            self.clear();self.network_count=0
            if provider!='aircraft.json':
                self.query_area=tuple(float(self.area[k].get()) for k in ('lat','lon','radius'))
                lat_view,lon_view,radius_view=self.query_area
                self.center=(lat_view,lon_view)
                span_lat=2.4*radius_view/111
                span_lon=span_lat/max(.1,np.cos(np.deg2rad(lat_view)))
                self.scale=max(.5,min(self.canvas.winfo_height()/span_lat,self.canvas.winfo_width()/span_lon))
                self.area_hint.set(f'Aktywny obszar: {lat_view:.5f}°, {lon_view:.5f}° · promień {radius_view:g} km. Przesuwanie mapy nie zmienia pobieranego obszaru; nowe ustawienia: Stop → Start.')
            self.signal_status.set('Internet: oczekiwanie na dane · lokalne ramki ADS-B: 0')
            self.attribution.set(PROVIDERS[provider][1] if provider in PROVIDERS else 'Źródło: własny aircraft.json')
            if provider=='OGN':
                from ogn_feed import stream,ATTRIBUTION
                self.attribution.set(ATTRIBUTION)
                def ogn(g):
                    failures=0
                    while not self.stop.is_set():
                        try:
                            stream(lat,lon,radius,self.stop,lambda r:self.emit('packet',r,g),lambda s:self.emit('ogn_status',s,g))
                        except Exception as exc:
                            failures+=1;delay=max(60,retry_delay(exc,failures))
                            self.emit('log',f'OGN: {exc} · ponowienie za {delay:g} s.',g)
                            if self.stop.wait(delay):break
                self.run(ogn);return
            def network(g):
                from aircraft_feed import fetch,local_server_refused
                self.emit('log',f'Źródło internetowe: {provider}. Obszar jest stały podczas odbioru; zmiany zastosuj po Stop.',g)
                failures=0
                while not self.stop.is_set():
                    try:
                        rows=fetch(url,origin='Sieć: '+provider);failures=0
                        for r in rows:self.emit('packet',r,g)
                        self.emit('network_status',dict(source=provider,count=len(rows),updated=time.strftime('%H:%M:%S'),interval=interval),g)
                        delay=interval
                    except Exception as exc:
                        if provider=='aircraft.json' and local_server_refused(url,exc):
                            return 'Brak lokalnego serwera aircraft.json pod '+url+'. Odbiór sieciowy zatrzymany. W Odbiorniku wybierz Użyj ADSB.lol, ustaw obszar i naciśnij Start albo uruchom własny readsb/dump1090.'
                        failures+=1;delay=max(interval,retry_delay(exc,failures))
                        self.emit('log',f'{provider}: {exc} · ponowienie za {delay:g} s. Ostatnie pozycje pozostają z widocznym wiekiem.',g)
                    if self.stop.wait(delay):break
            self.run(network);return
        self.clear();self.attribution.set('Źródło: lokalny odbiornik / nagranie')
        self.signal_status.set('Próbki I/Q: 0 · poprawne ramki ADS-B DF17: 0')
        try:
            source=self.source.get();cfg={k:float(v.get()) for k,v in self.vars.items() if k!='tone'}
            cfg.update(source=source,**self.rsp.config())
            cfg['biastee']=self.biastee.get()
            for k in ('rate','frequency','index','ppm'):cfg[k]=int(cfg[k])
            if self.mode.get().startswith('ADS'):
                cfg['frequency']=1090000000
                if source in ('RTL-SDR USB','SDRplay USB'):cfg['rate']=2000000
            elif self.mode.get()==vdl2.MODE:
                if source!='RTL-SDR USB':raise ValueError('VDL2: wybierz RTL-SDR USB.')
                vdl2.command()
                cfg.update(frequency=vdl2.CENTER,rate=vdl2.RATE,vdl2_max_ppm=self.selected_vdl2_filter())
            elif self.mode.get()==ACARS_MODE:
                if source not in USB_SOURCES:raise ValueError('ACARS: wybierz odbiornik USB.')
                cfg.update(frequency=ACARS_CENTER,rate=ACARS_RATE)
            elif source in ('RTL-SDR USB','SDRplay USB'):cfg['rate']=240000
            if cfg['rate']<8000 or cfg['index']<0:raise ValueError('Sprawdź próbkowanie i indeks.')
            if source=='RTL-SDR USB' and cfg['frequency']<24000000:
                # r32: RTL-SDR Blog V4 receives HF through its built-in upconverter (rated from 500 kHz).
                # Below 500 kHz it is experimental (outside the specification) – most NDB beacons are there.
                if cfg['frequency']<LF_EXPERIMENTAL_MIN:
                    raise ValueError(f'RTL-SDR: najniżej {LF_EXPERIMENTAL_MIN//1000} kHz (tryb eksperymentalny V4). Niżej użyj odbiornika fal długich.')
                # Tune beside the beacon: the RTL's DC spike stays away from the carrier.
                self.center_shift=LF_CENTER_SHIFT
                cfg['frequency']=int(cfg['frequency']+LF_CENTER_SHIFT)
            index=self.ids[self.device.current()] if self.device.current()>=0 else None
        except Exception as e:messagebox.showerror('Ustawienia',str(e),parent=self.w);return
        def receive(g):
            iq=source!='Audio AM / Malahit RX';block=self.processor(g,cfg['rate'],iq)
            if source=='RTL-SDR USB' and self.center_shift:
                beacon=cfg['frequency']-self.center_shift
                self.emit('log',lf_note(beacon),g)
            if self.running_mode==vdl2.MODE:
                decoder=vdl2.Decoder(self.stop,lambda data:self.emit('vdl2',data,g),lambda line:self.emit('log',line,g),
                                     max_ppm=cfg['vdl2_max_ppm'])
                try:rtl_stream(cfg,self.stop,block,lambda s:self.emit('log',s,g),on_raw=decoder.write)
                finally:decoder.finish()
                return
            if source in ('RTL-SDR USB','SDRplay USB'):rtl_stream(cfg,self.stop,block,lambda s:self.emit('log',s,g));block.finish();return
            if index is None:raise ValueError('Wybierz wejście audio.')
            import sounddevice as sd
            chunks=queue.Queue(maxsize=100)
            def callback(a,n,t,flags):
                if flags:self.health.gap(str(flags));self.emit('log','Przerwa audio: '+str(flags),g)
                try:chunks.put_nowait(a.copy())
                except queue.Full:self.health.gap('Przepełnienie wejścia audio');self.emit('log','Przepełnienie wejścia audio.',g)
            with sd.InputStream(device=index,channels=2 if iq else 1,samplerate=cfg['rate'],callback=callback):
                while not self.stop.is_set():
                    try:a=chunks.get(timeout=.2)
                    except queue.Empty:continue
                    block(a[:,0]+1j*a[:,1] if iq else a[:,0])
            block.finish()
        self.run(receive)
    def selected_vdl2_filter(self):
        value=self.vdl2_filter.get()
        return vdl2.FILTER_CHOICES.index(value) if value in vdl2.FILTER_CHOICES else vdl2.MAX_PPM

    def open_file(self):
        self.center_shift=0
        from tkinter import filedialog
        vdl=self.mode.get()==vdl2.MODE
        acars=self.mode.get()==ACARS_MODE
        if vdl:formats=[('VDL2 I/Q 1050 kS/s','*.iq *.u8 *.wav')]
        elif acars:formats=[('ACARS WAV PCM16 mono 48 kHz','*.wav')]
        else:formats=[('WAV PCM16 / ADS-B AVR','*.wav *.avr *.txt'),('Wszystkie','*.*')]
        path=filedialog.askopenfilename(parent=self.w,filetypes=formats)
        if not path:return
        if self.thread and self.thread.is_alive():return
        self.live_input=False
        self.clear();self.attribution.set('Źródło: lokalne nagranie')
        self.signal_status.set('Próbki I/Q: 0 · poprawne ramki ADS-B DF17: 0')
        iq=not acars and self.source.get()!='Audio AM / Malahit RX'
        max_ppm=self.selected_vdl2_filter() if vdl else None
        def receive(g):
            if vdl:
                self.replay_vdl2(g,path,max_ppm);return
            if Path(path).suffix.lower()!='.wav':
                if acars:raise ValueError('ACARS: wybierz WAV PCM16 mono 48 kHz.')
                if not self.running_mode.startswith('ADS'):raise ValueError('Radiolatarnie: wybierz WAV audio AM lub I/Q.')
                for line in Path(path).read_text(encoding='ascii').splitlines():
                    if self.stop.is_set():break
                    match=re.fullmatch(r'\s*\*?([0-9a-fA-F]{28});?\s*',line)
                    if match:
                        r=packet(match[1])
                        if r:self.emit('packet',r,g)
                        time.sleep(.03)
                return
            with wave.open(path,'rb') as w:
                if w.getsampwidth()!=2 or w.getcomptype()!='NONE' or w.getnchannels() not in (1,2):raise ValueError('Wymagany WAV PCM16 mono/stereo.')
                if iq and w.getnchannels()!=2:raise ValueError('I/Q wymaga dwóch kanałów.')
                if acars and (w.getnchannels()!=1 or w.getframerate()!=48000):raise ValueError('ACARS: wybierz WAV PCM16 mono 48 kHz.')
                rate=w.getframerate();block=self.processor(g,rate,iq)
                while not self.stop.is_set():
                    raw=w.readframes(rate//10)
                    if not raw:break
                    a=np.frombuffer(raw,dtype='<i2').reshape(-1,w.getnchannels())/32768
                    block(a[:,0]+1j*a[:,1] if iq else a[:,0]);time.sleep(.1)
                block.finish()
        self.run(receive)
    def replay_vdl2(self,g,path,max_ppm):
        from rtl_input import raw_iq
        block=self.processor(g,vdl2.RATE,True)
        is_wave=Path(path).suffix.lower()=='.wav'
        source=wave.open(path,'rb') if is_wave else open(path,'rb')
        with source:
            if is_wave and (source.getnchannels(),source.getsampwidth(),source.getframerate())!=(2,2,vdl2.RATE):
                raise ValueError('VDL2: wymagany WAV I/Q stereo PCM16 1050 kS/s lub surowe U8 przy 1050 kS/s.')
            decoder=vdl2.Decoder(self.stop,lambda data:self.emit('vdl2',data,g),lambda line:self.emit('log',line,g),
                                 sample_format='S16_LE' if is_wave else 'U8',max_ppm=max_ppm)
            try:
                while not self.stop.is_set():
                    raw=source.readframes(20000) if is_wave else source.read(40000)
                    if not raw:break
                    if is_wave:
                        samples=np.frombuffer(raw,dtype='<i2').astype(np.float32)/32768
                        z=samples.view(np.complex64)
                    else:
                        if len(raw)%2:raise ValueError('VDL2: plik U8 kończy się niepełną próbką I/Q.')
                        z=raw_iq(raw)
                    block(z);decoder.write(raw)
            finally:decoder.finish()
    def close(self):
        self.retuner.cancel()
        self.layout.capture();self.preferences.save({'panes':self.layout.ratios,'center':self.center,'scale':self.scale,'spectrum_visible':self.spectrum_visible})
        self.closed=True;self.stop.set()
        if self.tiles:self.tiles.close()
        from receiver_layout import cancel_callbacks
        cancel_callbacks(self.w);self.w.destroy()

def math_radians(value):return value*np.pi/180
