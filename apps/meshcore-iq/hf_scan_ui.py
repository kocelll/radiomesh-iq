"""RTL-SDR V4 HF scanner window with persistent, removable detections."""
import queue,threading,time
import tkinter as tk
from tkinter import ttk
from tkinter.font import Font
from hf_scan import RATE,RANGES,MIN_RF,MAX_RF,tuner_center,validate,sweep,Detections
from ui_theme import LIGHT,palette,scope_palette

LISTEN_PROFILES = {
    'KF': (500000, 29999999, '40 m', 7100000),
    'VHF': (30000000, 299999999, 'VHF 2 m', 145500000),
    'UHF': (300000000, MAX_RF, 'UHF 70 cm', 433500000),
    'AM lotnicze': (118000000, 136999999, 'Aircraft VHF AM', 120450000),
    'Radiosondy': (400150000, 406000000, 'Radiosondy 400–406 MHz', 403000000),
    'Radio': (MIN_RF, MAX_RF, '40 m', 7074000),
}

from view_layout import fit_window,wrap_toolbar


DECODERS=('CW','RTTY','FT8','FT4','JS8','WSPR','PSK31','Olivia','MFSK16')

class Window:
    def __init__(self,parent,available=lambda:True,on_decoder=None,profile=None,host=None):
        self.available=available;self.closed=False;self.thread=None;self.stop=threading.Event();self.stop.set();self.logs=[]
        self.profile=profile;self.reference=None
        low,high,band,dial=LISTEN_PROFILES.get(profile,(MIN_RF,MAX_RF,'40 m',7100000))
        self.catalog_range=(low,high)
        self.band_ranges={name:bounds for name,bounds in RANGES.items() if low<=bounds[0] and bounds[1]-1<=high}
        if profile=='VHF':self.band_ranges={'Radio UKF FM':(87500000,108000000),**self.band_ranges}
        self.radio=profile=='Radio';self.plan_scope=None
        if self.radio:
            import bandplan
            self.band_ranges={b['name']:(b['low'],b['high']) for b in bandplan.HAM}
            self.band_ranges.update({r['name']:(r['low'],r['high']) for rows in bandplan.OTHER.values() for r in rows})
        self.on_decoder=on_decoder;self.on_mesh=None;self.on_mesh_stop=None;self.on_mesh_show=None;self.mesh_running=lambda:False;self.mesh_reason=lambda:'';self.mesh_label=None;self.handoff_token=0;self.context=None;self.manual_dial=None;self.poll_timer=None;self.layout_timer=None;self.pending_reference=None;self.reference_targets=[]
        self.detection_targets=[];self.detection_labels=[]
        from hf_favorites import Favorites
        self.favorites=Favorites()
        self.favorite=None
        self.scan_channel=None
        self.filter_adjustment=None
        self.filter_edges=[]
        self.favorites_window=None
        from scanner_tuning import Tuning
        self.tuning=Tuning();self.tune_target=None
        self.settings_open=False;self.table_open=False;self.full_table_open=False;self.test_stop=threading.Event();self.test_thread=None;self.audio_error='';self.scan_history=None
        self.resume=threading.Event();self.force_hold=threading.Event();self.events=queue.Queue(128);self.preview=None;self.lock=threading.Lock();self.detections=Detections();self.dirty=False;self.last_save=0
        title=('Radio — słuchaj, skanuj, dekoduj' if profile=='Radio' else f'Nasłuch {profile}') if profile else 'Skaner KF / VHF / UHF'
        # host: an embedded_view.Host inside the main window (one-window layout) instead of a Toplevel.
        if host is not None:self.w=host;self.w.title(f'RadioMesh IQ — {title}')
        else:self.w=tk.Toplevel(parent);self.w.title(f'RadioMesh IQ — {title}');fit_window(self.w,1250,900,980,680)
        f=ttk.Frame(self.w,padding=8);f.pack(fill='both',expand=True)
        bar=ttk.Frame(f);bar.pack(fill='x')
        # Embedded in the main window, the view button names the view and the theme picker is in the header.
        if host is None:
            ttk.Label(bar,text=title,style='Title.TLabel').pack(side='left')
            from ui_theme import selector as theme_selector
            theme_selector(bar)
        from scanner_layout import Drawer
        body=ttk.Frame(f);body.pack(fill='both',expand=True)
        self.drawer=Drawer(body)
        workspace=ttk.Frame(body);workspace.pack(side='left',fill='both',expand=True)
        if self.radio:
            from band_tree import BandTree
            from hf_catalog import entries as catalog_entries
            self.band_tree=BandTree(body,self.pick_plan,on_station=self.use_reference,stations=catalog_entries('Wszystkie',MIN_RF,MAX_RF))
            self.band_tree.pack(side='left',fill='y',before=workspace)
            self.band_tree.on_home=lambda:self.labels_changed() if hasattr(self,'label_menu') else None
        self.drawer.workspace=workspace
        self.tools=ttk.LabelFrame(self.drawer.content,text='Narzędzia',padding=10)
        actions=ttk.Frame(f);actions.pack(fill='x',pady=(6,10),before=body)
        settings_actions=ttk.Frame(actions)
        start_action=self.radio_start if self.radio else (self.start_listening if profile else self.start)
        self.start_button=ttk.Button(actions,text='Start odbioru' if profile else 'Start skanowania',width=17,style='Start.TButton',command=start_action);self.start_button.pack(side='left',padx=4)
        self.stop_button=ttk.Button(actions,text='Stop',width=9,command=self.stop_rx);self.stop_button.pack(side='left',padx=4)
        self.radio_action=tk.StringVar(value='Słuchaj')
        if self.radio:
            choice=ttk.Frame(actions);choice.pack(side='left',padx=(10,6))
            self.action_buttons={}
            for label in ('Słuchaj','Skanuj'):
                button=ttk.Button(choice,text=label,width=8,command=lambda label=label:(self.radio_action.set(label),self.radio_action_changed()))
                button.pack(side='left');self.action_buttons[label]=button
            self.action_buttons['Słuchaj'].configure(style='Accent.TButton')
        self.next_button=ttk.Button(actions,text='Dalej',command=self.resume_scan);self.next_button.pack(side='left',padx=3)
        self.hold_button=ttk.Button(actions,text='Zatrzymaj na sygnale',command=self.force_hold.set);self.hold_button.pack(side='left',padx=3)
        self.table_button=ttk.Button(bar,text='Wykrycia ▾',command=self.toggle_table,style='MapBar.TButton');self.table_button.pack(side='left',padx=8)
        if profile:
            for widget in (self.next_button,self.hold_button,self.table_button):widget.pack_forget()
        if self.radio:
            # The action bar is laid out once (wrap_toolbar): scan buttons live in their own frame.
            self.scan_controls=ttk.Frame(actions);self.scan_controls.pack(side='left')
            self.next_button=ttk.Button(self.scan_controls,text='Dalej',command=self.resume_scan)
            self.hold_button=ttk.Button(self.scan_controls,text='Zatrzymaj na sygnale',command=self.force_hold.set)
        ttk.Button(actions,text='Stacje / częstotliwości',command=self.show_catalog).pack(side='left',padx=4)
        self.decoder_button=ttk.Button(actions,text='Dekoduj' if self.radio else 'Przekaż do dekodera',command=self.transfer);self.decoder_button.pack(side='left',padx=3)
        # Embedded (one window): no separate title row; the full-view button joins the action bar.
        embedded=host is not None and bool(profile)
        self.expand_button=ttk.Button(actions if embedded else bar,text='Pełne widmo · F11',command=self.toggle_full);self.expand_button.pack(side='left' if embedded else 'right',padx=(6,0) if embedded else 0)
        if embedded:bar.pack_forget()
        self.controls=ttk.LabelFrame(self.drawer.content,text='Odbiornik' if profile else 'Odbiornik i skanowanie',padding=10)
        self.source=tk.StringVar(value='RTL-SDR V4 USB')
        from malahit_scan import SOURCE
        self.source_picker=ttk.Combobox(self.controls,textvariable=self.source,values=['RTL-SDR V4 USB','SDRplay USB',SOURCE],state='readonly',width=30);self.source_picker.pack(fill='x')
        self.source_picker.bind('<<ComboboxSelected>>',self.source_changed)
        self.source_note=tk.StringVar(value='Automatyczne przestrajanie: RTL-SDR / SDRplay. Malahit: podgląd i odsłuch stałego wejścia I/Q, częstotliwość ustawiasz na radiu.')
        ttk.Label(self.controls,textvariable=self.source_note,wraplength=370).pack(fill='x',pady=6)
        ttk.Label(self.controls,text='Auto: po przestrojeniu program słucha ok. 2 s i rozpoznaje emisję (NFM, AM, SSB, CW, RTTY, PSK31); FT8 / FT4 / WSPR i pasma o stałym trybie – po częstotliwości.',wraplength=350).pack(fill='x')
        from sdrplay_controls import Controls
        self.rsp=Controls(self.controls,self.source,compact=True)
        self.malahit_controls=ttk.LabelFrame(self.controls,text='Malahit – stereo I/Q',padding=6)
        self.malahit_center=tk.StringVar(value='7.100000');self.malahit_rate=tk.StringVar(value='192000');self.malahit_swap=tk.BooleanVar(value=False)
        self.input_devices={};self.input_name=tk.StringVar()
        ttk.Label(self.malahit_controls,text='Wejście I/Q (nie RX audio)').pack(anchor='w')
        self.input_picker=ttk.Combobox(self.malahit_controls,textvariable=self.input_name,state='readonly');self.input_picker.pack(fill='x')
        ttk.Button(self.malahit_controls,text='Odśwież wejścia I/Q',command=self.refresh_inputs).pack(fill='x',pady=4)
        ttk.Label(self.malahit_controls,text='RF środka ustawione na radiu [MHz]').pack(anchor='w')
        self.center_entry=ttk.Entry(self.malahit_controls,textvariable=self.malahit_center);self.center_entry.pack(fill='x')
        ttk.Label(self.malahit_controls,text='Próbkowanie I/Q [Hz]').pack(anchor='w')
        self.rate_picker=ttk.Combobox(self.malahit_controls,textvariable=self.malahit_rate,values=['48000','96000','192000'],state='readonly');self.rate_picker.pack(fill='x')
        ttk.Checkbutton(self.malahit_controls,text='Zamień I / Q (odwróć widmo)',variable=self.malahit_swap).pack(anchor='w')
        modes=ttk.Frame(f,padding=(12,6));modes.pack(fill='x',pady=(0,8),before=body)
        from hf_modes import MODES,FILTER_PRESETS,FILTER_WIDTHS
        self.band=tk.StringVar(value=band)
        band_label=ttk.Label(modes,text='Pasmo:' if profile else 'Zakres skanu:');band_label.pack(side='left')
        picker=ttk.Combobox(modes,textvariable=self.band,values=[*self.band_ranges,'Własny zakres'],state='readonly',width=20);picker.pack(side='left',padx=4);picker.bind('<<ComboboxSelected>>',self.apply_range);self.band_picker=picker
        if self.radio:band_label.pack_forget();picker.pack_forget()   # the band list on the left replaces it
        self.mode=tk.StringVar(value='AM' if profile=='AM lotnicze' else 'Auto');self.dial=tk.StringVar(value=str(dial));self.frequency_mhz=tk.StringVar(value=f'{dial/1e6:.6f}');self.audio_enabled=tk.BooleanVar(value=True);self.volume=tk.DoubleVar(value=50)
        ttk.Label(modes,text='Tryb:').pack(side='left')
        self.mode_picker=ttk.Combobox(modes,textvariable=self.mode,values=('AM',) if profile=='AM lotnicze' else MODES,state='readonly',width=8);self.mode_picker.pack(side='left',padx=4)
        from auto_listen import AutoListener
        self.auto=AutoListener(self)
        ttk.Label(modes,textvariable=self.auto.text,style='MainMuted.TLabel').pack(side='left',padx=6)
        from band_tiles import Tiles
        self.band_memory=tk.StringVar(value='{}')
        self.band_tiles=Tiles(f,self.band_ranges,band,self.choose_band,self.band_memory)
        # Listening windows (KF / VHF / UHF): band tiles. The scan window keeps its range list (room for the waterfall).
        if profile and not self.radio and len(self.band_ranges)>1:self.band_tiles.pack(fill='x',padx=12,pady=(0,4),before=body)
        self.filter_preset=tk.StringVar(value=FILTER_PRESETS[0])
        self.filter_label=tk.StringVar()
        self.custom_filter_widths={mode:tk.StringVar(value='') for mode in FILTER_WIDTHS}
        self.custom_filter_text=tk.StringVar()
        self.custom_filter_mode=None
        self.active_filter=None
        filters=ttk.Frame(f,padding=(12,0));filters.pack(fill='x',before=body);self.filters_row=filters
        ttk.Label(filters,text='Filtr odbioru:').pack(side='left')
        ttk.Checkbutton(modes,text='Dźwięk',variable=self.audio_enabled).pack(side='left',padx=6)
        ttk.Label(modes,text='Głośność').pack(side='left')
        ttk.Scale(modes,from_=0,to=100,variable=self.volume,length=90).pack(side='left')
        # r29: NB / NR / ANF and the audio spectrogram in one compact menu.
        from audio_dsp_ui import DspMenu,AudioSpectrogram
        self.spectrogram_on=False
        # On the main row next to Dźwięk / Głośność, so it stays visible when the Radio view folds its settings.
        self.dsp_menu=DspMenu(modes,self.update_dsp,self.show_spectrogram);self.dsp_menu.pack(side='left',padx=(8,0))
        # r31: which known frequencies are named on the spectrum (every category can be hidden).
        import station_data
        from spectrum_labels import LabelMenu,load as load_labels
        self.home_position=station_data.home();self.label_settings=load_labels()
        self.known=tk.BooleanVar(value=True)
        self.label_menu=LabelMenu(modes,self.known,self.labels_changed,ask_home=self.ask_home)
        if self.radio:self.label_menu.pack(side='left',padx=(6,0))   # older scanner windows keep their layout
        self.known.trace_add('write',lambda *_:self.label_menu.refresh())
        self.dsp_settings=self.dsp_menu.dsp()
        self.squelch_enabled=tk.BooleanVar(value=False)
        self.squelch_db=tk.StringVar(value='-55')
        ttk.Checkbutton(filters,text='Squelch',variable=self.squelch_enabled).pack(side='right',padx=4)
        ttk.Label(filters,text='dBFS').pack(side='right')
        ttk.Spinbox(filters,textvariable=self.squelch_db,from_=-120,to=0,width=5).pack(side='right',padx=4)
        self.am_filter=tk.StringVar(value='6 kHz')
        if profile=='AM lotnicze':
            self.filter_picker=ttk.Combobox(filters,textvariable=self.am_filter,values=('4 kHz','6 kHz','8 kHz','10 kHz','Własny'),state='readonly',width=8)
        else:
            self.filter_picker=ttk.Combobox(filters,textvariable=self.filter_preset,values=(*FILTER_PRESETS,'Własny'),state='readonly',width=10)
        self.filter_picker.bind('<<ComboboxSelected>>',lambda event:self.select_filter_preset())
        self.filter_picker.pack(side='left',padx=4)
        self.custom_filter_controls=ttk.Frame(filters)
        self.custom_filter_entry=ttk.Entry(self.custom_filter_controls,textvariable=self.custom_filter_text,width=12)
        self.custom_filter_entry.pack(side='left')
        self.custom_filter_entry.bind('<Return>',self.apply_custom_filter)
        ttk.Label(self.custom_filter_controls,text='Hz lub kHz').pack(side='left',padx=4)
        ttk.Button(self.custom_filter_controls,text='Ustaw filtr',command=self.apply_custom_filter).pack(side='left')
        ttk.Label(filters,textvariable=self.filter_label,style='MainMuted.TLabel').pack(side='left',padx=6)
        self.custom_filter_feedback=tk.StringVar()
        ttk.Label(filters,textvariable=self.custom_filter_feedback,style='MainMuted.TLabel').pack(side='left',padx=4)
        ttk.Button(filters,text='Domyślny filtr',command=self.reset_filter).pack(side='left',padx=4)
        self.tool_actions=ttk.Frame(self.tools);self.tool_actions.pack(fill='x',pady=3)
        self.test_button=ttk.Button(self.tool_actions,text='Test dźwięku',command=self.test_audio);self.test_button.pack(side='left',padx=4)
        ttk.Button(self.tool_actions,text='Dekoder',command=self.transfer).pack(side='left',padx=6)
        self.mode_hint=tk.StringVar()
        display=ttk.Frame(f,padding=(12,8));display.pack(fill='x',before=modes)
        self.receiver_state=tk.StringVar(value='● Gotowy')
        from receiver_health import Monitor
        from level_meter import LevelMeter
        self.health=Monitor()
        LevelMeter(display,self.health).pack(side='right',padx=8)
        ttk.Label(display,textvariable=self.mode_hint,style='Readout.TLabel',font=('Consolas',18,'bold')).pack(side='left')
        self.plan_caption=tk.StringVar()
        if profile=='Radio':ttk.Label(display,textvariable=self.plan_caption,font=('Segoe UI',13,'bold')).pack(side='left',padx=14)
        ttk.Label(display,textvariable=self.receiver_state,style='MainMuted.TLabel').pack(side='right')
        self.audio_status=tk.StringVar(value='Dźwięk włączony · uruchom odbiór lub kliknij Test dźwięku.')
        self.audio_label=ttk.Label(f,textvariable=self.audio_status,wraplength=1200);self.audio_label.pack(fill='x',before=body,padx=12,pady=(0,8))
        self.spectrogram=AudioSpectrogram(f);self.spectrogram_before=body
        if self.dsp_menu.settings['spectrogram']:self.show_spectrogram(True)
        from hf_catalog import GROUPS
        refs=ttk.Frame(self.tools);refs.pack(fill='x',pady=2)
        self.known_group=tk.StringVar(value='Wszystkie')
        ttk.Checkbutton(refs,text='Znane częstotliwości',variable=self.known,command=self.redraw).pack(side='left')
        group=ttk.Combobox(refs,textvariable=self.known_group,values=GROUPS,state='readonly',width=15);group.pack(side='left',padx=5);group.bind('<<ComboboxSelected>>',lambda e:self.redraw())
        self.detection_markers=tk.BooleanVar(value=True)
        self.favorite_markers=tk.BooleanVar(value=True)
        ttk.Checkbutton(self.tools,text='Znaczniki wykryć',variable=self.detection_markers,
                        command=self.redraw).pack(anchor='w')
        ttk.Checkbutton(self.tools,text='Znaczniki ulubionych',variable=self.favorite_markers,
                        command=self.redraw).pack(anchor='w')
        ttk.Button(self.tools,text='Otwórz katalog częstotliwości',command=self.show_catalog).pack(fill='x',pady=5)
        ttk.Button(self.tools,text='Ulubione częstotliwości',command=self.show_favorites).pack(fill='x',pady=5)
        ttk.Button(self.tools,text='Dodaj bieżącą częstotliwość',command=self.add_current_favorite).pack(fill='x',pady=2)
        self.last_list_button=ttk.Button(self.tools,text='Skanuj ostatnią listę',command=lambda:self.scan_favorites(self.last_list.get()))
        self.last_list_button.pack(fill='x',pady=2)
        self.last_list=tk.StringVar(value='')
        self.scan_view=tk.StringVar(value='Całe pasmo')
        self.audio_snapshot=(False,'Auto',None,.25)
        row=ttk.Frame(self.controls);row.pack(fill='x')
        self.hold=tk.BooleanVar(value=True);self.hold_check=ttk.Checkbutton(row,text='Zatrzymaj po wykryciu sygnału',variable=self.hold);self.hold_check.pack(anchor='w',pady=4)
        ttk.Label(row,text='Skan fragmentami · 1 MS/s\nAuto podpowiada tryb z częstotliwości.',wraplength=290).pack(anchor='w',pady=4)
        row=ttk.Frame(self.tools);row.pack(fill='x',pady=3)
        ttk.Label(row,text='Głośniki:').pack(side='left')
        self.output=tk.StringVar(value='Domyślne głośniki');self.output_devices={}
        self.output_picker=ttk.Combobox(row,textvariable=self.output,state='readonly',width=24);self.output_picker.pack(side='left',padx=5,fill='x',expand=True)
        ttk.Button(self.tools,text='Odśwież głośniki',command=self.refresh_outputs).pack(fill='x',pady=4)
        ttk.Button(self.tools,text='Log RTL',command=self.show_log).pack(fill='x',pady=4)
        ttk.Button(self.tools,text='Wyczyść historię pasma',command=self.clear_scan_history).pack(fill='x',pady=4)
        self.record_audio=tk.BooleanVar(value=False)
        self.clip_status=tk.StringVar(value='WAV z AM, NFM, USB i LSB po automatycznym zatrzymaniu skanu na sygnale.')
        self.clip_check=ttk.Checkbutton(self.tools,text='Zapisuj audio po wykryciu sygnału',variable=self.record_audio)
        self.clip_check.pack(anchor='w',pady=3)
        if profile:
            for widget in (self.hold_check,self.last_list_button,self.clip_check):widget.pack_forget()
        ttk.Button(self.tools,text='Otwórz folder klipów WAV',command=self.open_clips).pack(fill='x',pady=3)
        ttk.Label(self.tools,textvariable=self.clip_status,wraplength=340).pack(fill='x',pady=3)
        self.refresh_outputs()
        self.vars={};self.entries=[];self.entry_keys={}
        for fields in [[('low','Od Hz','7000000'),('high','Do Hz','7200000'),('step','Krok Hz','100000'),('dwell','Czas / fragment s','2'),('threshold','Próg ponad szum dB','12'),('resume_silence','Wznów po ciszy (s, 0 = ręcznie)','2')], [('index','Indeks USB','0'),('gain','Gain dB (0 AUTO)','10'),('ppm','Korekcja PPM','0')]]:
            row=ttk.Frame(self.controls);row.pack(fill='x',pady=3)
            for i,(k,label,value) in enumerate(fields):
                cell=ttk.Frame(row);cell.grid(row=i//2,column=i%2,sticky='ew',padx=4,pady=4);row.columnconfigure(i%2,weight=1)
                ttk.Label(cell,text=label).pack(anchor='w');self.vars[k]=tk.StringVar(value=value)
                entry=ttk.Entry(cell,textvariable=self.vars[k],width=12);entry.pack(fill='x');self.entries.append(entry);self.entry_keys[k]=entry
        self.vars['biastee']=tk.BooleanVar(value=False)
        self.bias_check=ttk.Checkbutton(self.controls,text='Bias-Tee — zasilanie anteny USB (przy Start)',variable=self.vars['biastee'])
        self.bias_check.pack(anchor='w',padx=4,pady=4)
        self.status=tk.StringVar(value=self.detections.error or 'Gotowy. Wykrycie oznacza sygnał ponad szum, nie rozpoznaną emisję.')
        self.status_label=ttk.Label(f,textvariable=self.status,wraplength=1200);self.status_label.pack(fill='x',pady=3)
        self.pane=ttk.Panedwindow(workspace,orient='vertical');self.pane.pack(fill='both',expand=True)
        from hf_panorama import ScanSpectrum
        self.spectrum=ScanSpectrum(self.pane,monitor=self.health);self.pane.add(self.spectrum,weight=3);self.spectrum.on_overlay=self.markers;self.spectrum.on_tune=self.tune
        self.preview_range=tk.StringVar(value='Całe')
        self.custom_span=tk.StringVar(value='25000')
        range_bar=ttk.Frame(self.spectrum)
        range_bar.pack(fill='x',before=self.spectrum.controls);self.range_bar=range_bar
        ttk.Label(range_bar,text='Szerokość widma:').pack(side='left')
        choices=ttk.Combobox(range_bar,textvariable=self.preview_range,
                             values=('25 kHz','100 kHz','250 kHz','Całe','Własne'),state='readonly',width=12)
        choices.pack(side='left',padx=4)
        ttk.Label(range_bar,text='Dane widma:').pack(side='left',padx=(12,4))
        view=ttk.Combobox(range_bar,textvariable=self.scan_view,values=('Całe pasmo','Fragment'),state='readonly',width=13)
        view.pack(side='left')
        view.bind('<<ComboboxSelected>>',lambda event:self.redraw())
        custom_range=ttk.Frame(self.spectrum)
        span_entry=ttk.Entry(custom_range,textvariable=self.custom_span,width=10)
        span_entry.pack(side='left',padx=(5,2))
        ttk.Label(custom_range,text='Hz').pack(side='left')
        ttk.Button(custom_range,text='Ustaw zakres',command=lambda:self.set_preview_range(custom=True)).pack(side='left',padx=4)
        def show_custom_range(*_):
            if self.preview_range.get()=='Własne':custom_range.pack(fill='x',before=self.spectrum.controls)
            else:custom_range.pack_forget()
        self.preview_range.trace_add('write',show_custom_range)
        choices.bind('<<ComboboxSelected>>',lambda event:self.set_preview_range())
        span_entry.bind('<Return>',lambda event:self.set_preview_range(custom=True))
        self.marker_hint='Wykrycia: złote · katalog: zielony · najedź na znacznik, aby odczytać szczegóły'
        self.marker_info=tk.StringVar(value=self.marker_hint)
        marker_label=ttk.Label(self.spectrum,textvariable=self.marker_info,style='MainMuted.TLabel')
        marker_label.pack(fill='x',before=self.spectrum.canvas);self.marker_label=marker_label
        marker_label.bind('<Configure>',lambda event:marker_label.configure(wraplength=event.width))
        self.rds_channel=None
        self.rds_name=tk.StringVar(value='Stacja RDS: —')
        self.rds_text=tk.StringVar(value='RadioText: —')
        self.rds_panel=ttk.Frame(self.spectrum)
        ttk.Label(self.rds_panel,textvariable=self.rds_name,style='Title.TLabel').pack(fill='x')
        rds_text_label=ttk.Label(self.rds_panel,textvariable=self.rds_text)
        rds_text_label.pack(fill='x')
        self.rds_panel.bind('<Configure>',lambda event:rds_text_label.configure(wraplength=event.width))
        self.spectrum.canvas.bind('<Motion>',self.inspect_spectrum_marker,add='+')
        self.spectrum.canvas.bind('<Leave>',lambda event:self.marker_info.set(self.marker_hint),add='+')
        self.spectrum.canvas.bind('<ButtonRelease-1>',self.click_spectrum)
        from scanner_tuning import MarkerDrag
        self.marker_drag=MarkerDrag(self)
        self.overview=tk.Canvas(workspace,height=58,bg='#071426',highlightthickness=0);self.overview.pack(fill='x',pady=3,before=self.pane);self.overview.bind('<Configure>',lambda e:self.draw_overview());self.overview.bind('<ButtonRelease-1>',self.pick_overview)
        self.overview.bind('<Motion>',self.inspect_overview)
        self.overview.bind('<Leave>',lambda event:self.marker_info.set(self.marker_hint))
        from action_cursor import bind_canvas
        bind_canvas(self.overview, lambda event: self.overview_key(event) in self.lookup)
        self.bottom=ttk.Frame(self.pane);self.pane.add(self.bottom,weight=1)
        row=ttk.Frame(self.bottom);row.pack(fill='x')
        ttk.Label(row,text='Zapisane wykrycia',style='Title.TLabel').pack(side='left',padx=4)
        row=ttk.Frame(self.bottom);row.pack(fill='x',pady=(2,4))
        ttk.Button(row,text='Obserwuj wybraną',command=self.watch,style='MainStart.TButton').pack(side='left',padx=4)
        ttk.Button(row,text='Usuń zaznaczone',command=self.remove).pack(side='left',padx=4)
        ttk.Button(row,text='Usuń wszystkie',command=lambda:self.remove(True)).pack(side='left',padx=4)
        cols=('frequency','mode','width','above','level','count','last')
        tableframe=ttk.Frame(self.bottom);tableframe.pack(fill='both',expand=True)
        self.table=ttk.Treeview(tableframe,columns=cols,show='headings',height=4,selectmode='extended',style='Mesh.Treeview')
        tableframe.rowconfigure(0,weight=1);tableframe.columnconfigure(0,weight=1)
        self.table.grid(row=0,column=0,sticky='nsew')
        for col,label,width in zip(cols,['MHz','Tryb (auto)','Pasmo Hz','Nad szumem dB','Szczyt dBFS','Odbiory','Ostatnio'],[120,90,95,124,106,74,165]):
            self.table.heading(col,text=label,anchor='w');self.table.column(col,width=width,minwidth=48,anchor='w')
        scroll=ttk.Scrollbar(tableframe,command=self.table.yview);scroll.grid(row=0,column=1,sticky='ns')
        horizontal=ttk.Scrollbar(tableframe,orient='horizontal',command=self.table.xview);horizontal.grid(row=1,column=0,sticky='ew')
        self.table.configure(yscrollcommand=scroll.set,xscrollcommand=horizontal.set)
        from table_layout import FitColumns
        self.table_layout=FitColumns(self.table,heading_font=Font(root=self.w,family='Segoe UI',size=9,weight='bold'))
        self.table.tag_configure('even',background=palette()['raised'])
        self.table.tag_configure('odd',background=palette()['panel'])
        self.table.bind('<<TreeviewSelect>>',lambda e:self.redraw());self.table.bind('<Double-1>',lambda e:self.watch())
        self.lookup={};self.full=False
        self.pane.forget(self.bottom)
        from scanner_layout import Panels
        self.panels=Panels(settings_actions,self.drawer,self.controls,self.tools,lambda:self.toggle_full(False),receiver_open=False)
        from bias_toggle import bias_toggle
        self.bias_toolbar=bias_toggle(settings_actions,self.vars['biastee'],busy=lambda:bool(self.thread and self.thread.is_alive()),status=self.status.set)
        self.bias_toolbar.pack(side='left',padx=6)
        settings_actions.pack(side='left')
        wrap_toolbar(actions)
        from view_layout import FullView
        self.full_view=FullView(f,self.pane,[('Start odbioru',start_action),('Stop odbioru',self.stop_rx),
                                           ('Zatrzymaj skan',self.force_hold.set),('Wznów skan',self.resume_scan),
                                           ('Wyjdź · Esc',lambda:self.toggle_full(False))],
                                window=self.w,restore=lambda:self.toggle_full(False))
        self.full_view.add_readout(self.mode_hint)
        self.full_table_button=ttk.Button(self.full_view.bar,text='Wykrycia ▾',command=self.toggle_table,style='MapBar.TButton')
        self.full_table_button.pack(side='left',padx=2)
        if profile:
            self.overview.pack_forget()
            self.full_table_button.pack_forget()
            for label in ('Zatrzymaj skan','Wznów skan'):self.full_view.buttons[label].pack_forget()
        self.settings_button=self.panels.receiver_button
        from preferences import Preferences,PaneLayout
        self.layout=PaneLayout(self.pane)
        self.spectrum.controls.on_options_changed=self.schedule_layout
        self.refresh_inputs()
        if profile:
            range_low,range_high=self.band_ranges[band]
            self.vars['low'].set(str(range_low));self.vars['high'].set(str(range_high))
        preference_key='hf_scan' if profile is None else 'listen_'+profile.replace(' ','_').lower()
        tuning_values={'filter_preset':self.filter_preset,'squelch_enabled':self.squelch_enabled,
                       'squelch_db':self.squelch_db,**{f'filter_hz_{mode}':value for mode,value in self.custom_filter_widths.items()}}
        if profile:tuning_values.update(dial=self.dial,am_filter=self.am_filter)
        self.preferences=Preferences(preference_key,self.w,dict(self.vars,**self.rsp.vars,**tuning_values,source=self.source,hold=self.hold,band=self.band,band_memory=self.band_memory,mode=self.mode,volume=self.volume,known=self.known,known_group=self.known_group,last_list=self.last_list,record_audio=self.record_audio,malahit_center=self.malahit_center,malahit_rate=self.malahit_rate,malahit_swap=self.malahit_swap,detection_markers=self.detection_markers,favorite_markers=self.favorite_markers,**{'waterfall_'+k:v for k,v in self.spectrum.controls.variables.items()}),widgets={'output':self.output_picker,'malahit_input':self.input_picker})
        extra=self.preferences.restore();self.layout.ratios=extra.get('panes',{})
        self.band_tiles.mark(self.band.get())
        self.spectrum.controls.variables['markers'].trace_add('write',self.markers_changed)
        self.markers_changed()
        from receiver_defaults import Defaults
        self.defaults=Defaults(self.controls,self.preferences,lambda:bool(self.thread and self.thread.is_alive()),self.reset_changed,self.spectrum,self.status)
        if self.known_group.get() not in GROUPS:self.known_group.set('Wszystkie')
        if self.mode.get() not in MODES:self.mode.set('Auto')
        self.volume.set(min(100,max(0,self.volume.get())))
        self.mode.trace_add('write',lambda *a:self.update_mode(True))
        self.mode.trace_add('write',lambda *a:(self.auto.reset(),self.auto.schedule()))
        for variable in (self.audio_enabled,self.volume,self.output):variable.trace_add('write',lambda *a:self.update_mode())
        for variable in (self.squelch_enabled,self.squelch_db):variable.trace_add('write',lambda *a:self.update_audio_settings())
        self.pane.bind('<Configure>',lambda e:self.schedule_layout())
        self.w.bind('<F11>',lambda e:self.toggle_full());self.w.bind('<Escape>',lambda e:self.toggle_full(False));self.w.protocol('WM_DELETE_WINDOW',self.close)
        if not profile:
            try:self.dial.set(str(round((float(self.vars['low'].get())+float(self.vars['high'].get()))/2)))
            except (ValueError,OverflowError):pass
        from frequency_controls import Bar
        self.frequency_bar=Bar(self.spectrum,lambda:float(self.dial.get()),self.set_frequency,self.status.set,[self.dial,self.mode],
                               button='Przejdź i słuchaj',prominent=True,auto_step=self.automatic_step,jump_hint=True)
        self.frequency_bar.pack(fill='x',before=range_bar);self.frequency_bar.attach(self.spectrum)
        if profile=='AM lotnicze':
            self.frequency_bar.step.set('8,333 kHz')
            self.set_air_filter()
        self.overview.bind('<<ThemeChanged>>',lambda event:self.draw_overview(),add='+')
        self.w.update_idletasks()
        if self.radio:
            # Radio: frequency, bands, spectrum and Start on top; the rest folds under "Więcej ustawień".
            self.hidden_rows={}
            self.more_button=ttk.Button(modes,text='Więcej ustawień ▾',command=self.toggle_more)
            self.more_button.pack(side='right')
            self.more_open=True;self.toggle_more(False)
            self.build_result_panel(workspace)
        self.update_mode();self.fill_table();self.source_changed();self.poll()
        from spectrum_controls import PREVIEW_MAX_HZ
        self.spectrum.controls.poll_preview(self.poll_spectrum,lambda:bool(
            (self.preview is not None or (self.thread and self.thread.is_alive()))
            and self.spectrum.winfo_ismapped() and not self.full_view.plot_paused),
            lambda:5 if self.spectrum.wide else PREVIEW_MAX_HZ)
    def refresh_inputs(self):
        if self.thread and self.thread.is_alive():return
        from malahit_scan import inputs
        try:self.input_devices={name:i for i,name in inputs()}
        except Exception as e:self.status.set('Nie odczytano wejść I/Q: '+str(e));return
        self.input_picker.configure(values=list(self.input_devices))
        if self.input_name.get() not in self.input_devices:
            candidate=next((name for name in self.input_devices if 'malahit' in name.lower() and ('iq' in name.lower() or 'i/q' in name.lower())),None)
            self.input_name.set(candidate or '')
    def source_changed(self,event=None):
        if self.thread and self.thread.is_alive():self.source.set(self.running_source);return
        manual=self.source.get().startswith('Malahit')
        self.malahit_controls.pack_forget()
        if manual:
            self.malahit_controls.pack(fill='x',after=self.source_picker,pady=5);self.refresh_inputs()
            try:self.dial.set(str(float(self.malahit_center.get().replace(',','.'))*1e6));self.update_mode()
            except ValueError:pass
        self.start_button.configure(text='Start I/Q' if manual else (('Start skanu' if self.radio_action.get()=='Skanuj' else 'Start odbioru') if self.radio else ('Start odbioru' if self.profile else 'Start skanowania')))
        self.source_note.set('Malahit: ustaw częstotliwość i USB I/Q na radiu. Wpisz poniżej ten sam środek RF. Program odbiera dostępny fragment; nie przestraja radia i nie wykonuje automatycznego obiegu pasma.' if manual else 'RTL-SDR / SDRplay: program przestraja odbiornik.')
        self.poll()
    def emit(self,kind,value):
        try:self.events.put_nowait((kind,value))
        except queue.Full:pass
    def apply_range(self,event=None):
        if self.band.get() in self.band_ranges:
            low,high=self.band_ranges[self.band.get()];self.vars['low'].set(str(low));self.vars['high'].set(str(high))
            self.context=None;self.manual_dial=None;self.dial.set(str(round((low+high)/2)))
            # These are overlapping SDR capture fragments, not an airband channel raster.
            if low>=30000000:self.vars['step'].set('250000' if high-low>1000000 else '100000')
        if hasattr(self,'band_tiles'):self.band_tiles.mark(self.band.get())
        self.update_mode();self.draw_overview()
    def choose_band(self,name):
        """A band tile: open the band where you last were, in its mode (Auto stays Auto)."""
        if name not in self.band_ranges:return
        dial,mode=self.band_tiles.recall(name)
        self.band.set(name);self.apply_range()
        if self.mode.get()!='Auto' and self.profile!='AM lotnicze' and mode in self.mode_picker['values']:self.mode.set(mode)
        if not self.profile:return
        low,high=self.band_ranges[name]
        target=dial if dial is not None else float(self.dial.get())
        target=min(high,max(low,target))
        if self.thread and self.thread.is_alive() and not self.stop.is_set():self.set_frequency(target)
        else:self.dial.set(str(round(target)));self.update_mode()
    def more_rows(self):
        return (self.filters_row,self.audio_label,self.range_bar,self.marker_label,
                self.spectrum.description,self.spectrum.info_label)
    def toggle_more(self,value=None):
        """Show or fold the secondary rows of the Radio window (filter, audio status, spectrum options)."""
        value=not self.more_open if value is None else bool(value)
        if value==self.more_open:return
        self.more_open=value
        for widget in self.more_rows():
            if not value and widget.winfo_manager()=='pack':
                info=widget.pack_info();master=info.pop('in');slaves=master.pack_slaves();index=slaves.index(widget)
                self.hidden_rows[widget]=(info,master,slaves[index-1] if index else None,slaves[index+1] if index+1<len(slaves) else None)
                widget.pack_forget()
            elif value and widget in self.hidden_rows:
                info,master,before,after=self.hidden_rows.pop(widget)
                if before is not None and before.winfo_manager()=='pack':widget.pack(in_=master,after=before,**info)
                elif after is not None and after.winfo_manager()=='pack':widget.pack(in_=master,before=after,**info)
                else:widget.pack(in_=master,**info)
        self.more_button.configure(text='Mniej ustawień ▴' if value else 'Więcej ustawień ▾')
    def radio_action_changed(self):
        """Radio window: one Start for both; scanning shows its own buttons."""
        scanning=self.radio_action.get()=='Skanuj'
        for label,button in self.action_buttons.items():
            button.configure(style='Accent.TButton' if label==self.radio_action.get() else 'TButton')
        for widget in (self.next_button,self.hold_button):
            if scanning and not widget.winfo_manager():widget.pack(side='left',padx=3)
            elif not scanning:widget.pack_forget()
        if not self.source.get().startswith('Malahit'):
            self.start_button.configure(text='Start skanu' if scanning else 'Start odbioru')
        scope=self.plan_scope[2] if self.plan_scope else self.band.get()
        self.status.set(f'Skanowanie: {scope}. Wybierz pasmo lub segment po lewej i naciśnij Start skanu.' if scanning
                        else 'Słuchanie: wybierz pasmo, segment albo kliknij w widmo.')
    def dab_active(self):
        return bool(getattr(self,'dab_panel',None)) and self.dab_panel.active()
    def dab_pick(self,target):
        """DAB+ (UX53-r35): welle-cli takes the tuner; the DAB+ panel lists stations."""
        if getattr(self,'dab_panel',None) is None:
            import dab_ui
            self.dab_panel=dab_ui.Panel(self.dab_parent,self)
        if not self.dab_panel.winfo_manager():
            # The tuner belongs to welle-cli now: the DAB+ panel takes the spectrum's place.
            self.pane.pack_forget();self.dab_panel.pack(fill='both',expand=True,pady=(4,0))
        scan=target['dab']=='scan'
        go=self.dab_panel.scan if scan else (lambda:self.dab_panel.open_block(target['dab']))
        self.status.set('DAB+: skan pasma III…' if scan else f"DAB+: {target['label']} · {target['hz']/1e6:.3f} MHz")
        if self.thread and self.thread.is_alive():
            self.stop_rx();self.after_stop(go)
        else:go()
    def dab_closed(self):
        """DAB+ stopped: the spectrum comes back."""
        if getattr(self,'dab_panel',None) is not None and self.dab_panel.winfo_manager():self.dab_panel.pack_forget()
        if not self.pane.winfo_manager():self.pane.pack(fill='both',expand=True)
    def radio_start(self):
        if self.dab_active():self.dab_panel.stop()
        if self.radio_action.get()!='Skanuj':return self.start_listening()
        low,high=self.plan_scope[:2] if self.plan_scope else self.band_ranges.get(self.band.get(),(None,None))
        if low is None:self.status.set('Wybierz pasmo lub segment do skanowania.');return
        self.vars['low'].set(str(int(low)));self.vars['high'].set(str(int(high)))
        if low>=30000000:self.vars['step'].set('250000' if high-low>1000000 else '100000')
        self.start()
    def pick_plan(self,target):
        """A row in the band list: tune there in the segment's mode; while scanning, rescan that range."""
        if target.get('dab'):return self.dab_pick(target)
        if self.dab_active():self.dab_panel.stop()
        if target.get('mesh'):
            # Mesh and APRS decoding run in the main window's receiver: hand the tuner over there.
            if self.on_mesh is None:self.status.set('Sieci mesh: otwórz okno Radio z głównego programu.');return
            self.status.set(f"{target['label']}: przekazuję odbiornik do dekodera sieci (okno Sieci / APRS)…")
            self.on_mesh(target['mesh']);return
        hz=float(target['hz']);mode=target.get('mode') or 'Auto'
        self.plan_scope=(target['low'],target['high'],target['label'])
        name=target.get('band')
        if name in self.band_ranges and name!=self.band.get():
            self.band.set(name);low,high=self.band_ranges[name]
            self.vars['low'].set(str(low));self.vars['high'].set(str(high))
        if mode in self.mode_picker['values'] and self.mode.get()!=mode:self.mode.set(mode)
        running=bool(self.thread and self.thread.is_alive() and not self.stop.is_set())
        note=f" — {target['note']}" if target.get('note') else ''
        self.status.set(f"{target['label']} · {hz/1e6:.4f} MHz · {mode}{note}")
        if running and self.radio_action.get()=='Skanuj':
            self.stop_rx();self.after_stop(self.radio_start)
        elif running:self.set_frequency(hz)
        else:self.dial.set(str(round(hz)));self.update_mode()
    def after_stop(self,action,deadline=None):
        deadline=deadline or time.monotonic()+8
        if self.closed:return
        if self.thread and self.thread.is_alive():
            if time.monotonic()<deadline:self.w.after(80,lambda:self.after_stop(action,deadline))
            return
        action()
    def start_listening(self):
        self.start(float(self.dial.get()))

    def automatic_step(self,hz):
        from frequency_controls import MODE_STEPS
        from hf_modes import resolve

        mode=self.scan_channel['mode'] if self.scan_channel else resolve(self.mode.get(),hz)[0]
        if mode=='AM' and 118000000<=hz<137000000:
            return '8,333 kHz'
        return MODE_STEPS.get(mode,'100 Hz')

    def squelch_threshold(self):
        if not self.squelch_enabled.get():
            return None
        try:
            threshold=float(self.squelch_db.get().replace(',','.'))
        except ValueError:
            return -55
        return threshold if -120<=threshold<=0 else -55

    def update_audio_settings(self):
        threshold=self.squelch_threshold()
        with self.lock:
            self.audio_snapshot=(*self.audio_snapshot[:9],threshold,*self.audio_snapshot[10:])

    def update_dsp(self,dsp):
        self.dsp_settings=dsp
        with self.lock:
            if len(self.audio_snapshot)>=10:self.audio_snapshot=(*self.audio_snapshot[:10],dsp)

    def show_spectrogram(self,on):
        self.spectrogram_on=bool(on)
        if on:self.spectrogram.pack(fill='x',padx=12,pady=(0,6),before=self.spectrogram_before)
        else:self.spectrogram.pack_forget();self.spectrogram.clear()

    def set_air_filter(self):
        widths={'4 kHz':4000,'6 kHz':6000,'8 kHz':8000,'10 kHz':10000}
        self.filter_adjustment=('AM',widths[self.am_filter.get()]) if self.am_filter.get() in widths else None
        self.update_mode()
    def select_filter_preset(self):
        from hf_modes import filter_limits

        if self.custom_filter_selected() and self.active_filter is not None:
            mode,width=self.active_filter
            saved=self.custom_filter_widths.get(mode)
            low,high=filter_limits(mode)
            if saved is not None and not saved.get() and low<=width<=high:
                saved.set(str(width))
        if self.profile=='AM lotnicze':
            self.set_air_filter()
            return
        self.filter_adjustment=None
        self.update_mode()

    def custom_filter_selected(self):
        return (self.am_filter if self.profile=='AM lotnicze' else self.filter_preset).get()=='Własny'

    def receive_filter_adjustment(self,mode):
        from hf_modes import filter_limits

        if self.custom_filter_selected() and mode in self.custom_filter_widths:
            saved=self.custom_filter_widths[mode].get()
            low,high=filter_limits(mode)
            if saved.isascii() and saved.isdigit() and len(saved)<=6 and low<=int(saved)<=high:
                return mode,int(saved)
        return self.filter_adjustment

    def apply_custom_filter(self,event=None):
        from hf_modes import parse_filter_width

        if self.custom_filter_mode is None:
            return 'break'
        try:
            width=parse_filter_width(self.custom_filter_text.get(),self.custom_filter_mode)
        except ValueError as error:
            self.custom_filter_feedback.set(str(error))
        else:
            self.custom_filter_widths[self.custom_filter_mode].set(str(width))
            self.custom_filter_feedback.set('')
            self.update_mode()
        return 'break'

    def update_mode(self,recompute=False):
        from hf_modes import FILTER_WIDTHS,resolve
        if recompute and self.context and not self.manual_dial:
            center,focus,held=self.context
            self.dial.set(str(round(resolve(self.mode.get(),focus,peak=held)[1])))
        try:
            frequency=float(self.dial.get());mode,dial,reason=resolve(self.mode.get(),frequency)
        except ValueError:return
        recognised=self.auto.override(frequency) if hasattr(self,'auto') else None
        if recognised:mode,dial,reason=recognised.mode,frequency,recognised.label
        selection=recognised.mode if recognised else self.mode.get()
        if self.radio:
            import bandplan
            self.plan_caption.set(bandplan.caption(frequency))
            self.band_tree.follow(frequency)
            decodable=mode in ('CW','RTTY','FT8','FT4','JS8','WSPR','PSK31','Olivia','MFSK16')
            self.decoder_button.configure(text=f'Dekoduj {mode}' if decodable else 'Rozpoznaj i dekoduj')
        if hasattr(self,'band_tiles') and self.band.get() in self.band_ranges:self.band_tiles.remember(self.band.get(),frequency,self.mode.get())
        if self.tune_target is not None or self.manual_dial:dial=frequency
        channel=self.scan_channel or self.favorite
        if self.scan_channel:
            mode,dial=channel['mode'],channel['frequency']
        _,_,bandwidth=self.filter_spec()
        self.active_filter=(mode,bandwidth)
        can_adjust=mode in FILTER_WIDTHS and not self.scan_channel
        custom_mode=mode if can_adjust and self.custom_filter_selected() else None
        if custom_mode!=self.custom_filter_mode:
            self.custom_filter_mode=custom_mode
            self.custom_filter_feedback.set('')
            if custom_mode:
                self.custom_filter_text.set(self.custom_filter_widths[mode].get() or str(bandwidth))
                self.custom_filter_controls.pack(side='left',padx=4,after=self.filter_picker)
            else:
                self.custom_filter_controls.pack_forget()
        adjustment=self.receive_filter_adjustment(mode)
        custom=not custom_mode and adjustment and adjustment[0]==mode and self.profile!='AM lotnicze' and not self.scan_channel
        self.filter_label.set(('Ręczny · ' if custom else '')+f'{bandwidth/1000:g} kHz'.replace('.',','))
        self.filter_picker.state(['!disabled'] if can_adjust else ['disabled'])
        self.frequency_mhz.set(f'{dial/1e6:.6f}')
        rds_channel=round(dial) if mode=='WFM' and 87_500_000<=dial<=108_000_000 else None
        if rds_channel!=self.rds_channel:
            self.rds_channel=rds_channel
            self.show_rds()
            if rds_channel is None:self.rds_panel.pack_forget()
            else:self.rds_panel.pack(fill='x',before=self.spectrum.canvas,pady=(2,4))
        caption=f'{self.mode.get()} → {mode} · {dial/1e6:.6f} MHz'
        if channel and (dial,mode)==(channel['frequency'],channel['mode']):
            caption=f"{channel['name']} · {mode} · {dial/1e6:.6f} MHz · filtr {bandwidth} Hz"
        self.mode_hint.set(caption)
        with self.lock:
            self.audio_snapshot=(self.audio_enabled.get(),selection,self.manual_dial,self.volume.get()/100,
                                 self.output_devices.get(self.output.get()),self.tune_target,self.favorite,
                                 adjustment,self.filter_preset.get(),self.squelch_threshold(),self.dsp_settings)
        self.dsp_menu.set_mode(mode)
        if self.audio_enabled.get():self.audio_error=''
        if not self.audio_enabled.get():self.audio_status.set(self.audio_error or 'Dźwięk wyłączony · zaznacz Dźwięk, aby słuchać.')
        elif self.volume.get()==0:self.audio_status.set('Głośność 0% · przesuń suwak, aby słuchać.')
        else:self.audio_status.set('Dźwięk włączony · '+self.output.get())
        if hasattr(self,'spectrum'):
            self.spectrum.follow(dial)
            if self.spectrum.latest is None:self.spectrum.nominal=(frequency,RATE)
            self.spectrum.draw()
    def reset_changed(self):
        self.pending_reference=None;self.tune_target=None;self.tuning.clear();self.context=None;self.manual_dial=None
        self.filter_adjustment=None
        self.filter_preset.set('Domyślny')
        self.audio_enabled.set(True)
        if self.profile=='AM lotnicze':self.set_air_filter()
        self.apply_range();self.source_changed();self.update_mode();self.redraw()
    def apply_frequency(self):
        try:
            hz=round(float(self.frequency_mhz.get().replace(',','.'))*1e6)
            if not MIN_RF<=hz<=MAX_RF:raise ValueError()
        except (ValueError,OverflowError):self.status.set('Wpisz częstotliwość 0,5–1766 MHz.');return
        self.use_reference(dict(frequency=hz,mode=self.mode.get(),name='Odsłuch'))
    def refresh_outputs(self):
        from hf_audio import outputs
        try:self.output_devices={label:device for device,label in outputs()}
        except Exception:self.output_devices={}
        self.output_picker.configure(values=['Domyślne głośniki',*self.output_devices])
        if self.output.get() not in self.output_devices:self.output.set('Domyślne głośniki')
    def test_audio(self):
        if self.test_thread and self.test_thread.is_alive():return
        from hf_audio import test_tone
        device=self.output_devices.get(self.output.get());volume=self.volume.get()/100;self.test_stop.clear()
        self.audio_status.set('Test głośników · krótki ton 600 Hz…')
        def worker():
            try:test_tone(device,volume,self.test_stop);self.emit('audio_test','Test zakończony · jeśli tonu nie słychać, wybierz inne głośniki w Narzędziach.')
            except Exception as e:self.emit('audio_test','Błąd głośników: '+str(e))
        self.test_thread=threading.Thread(target=worker,daemon=True);self.test_thread.start()
    def toggle_settings(self,value=None):
        if value is None:self.panels.toggle('receiver')
        else:
            self.panels.receiver_open=bool(value);self.panels.sync()
        self.settings_open=self.panels.receiver_open
    def toggle_table(self,value=None):
        if self.full:self.full_table_open=not self.full_table_open if value is None else bool(value)
        else:self.table_open=not self.table_open if value is None else bool(value)
        self.sync_table()
    def sync_table(self):
        opened=self.full_table_open if self.full else self.table_open
        if opened:
            if str(self.bottom) not in tuple(map(str,self.pane.panes())):self.pane.add(self.bottom,weight=1);self.schedule_layout()
        elif str(self.bottom) in tuple(map(str,self.pane.panes())):self.pane.forget(self.bottom)
        self.layout.show_controls()
        self.table_button.configure(text='Wykrycia ▴' if self.table_open else 'Wykrycia ▾')
        self.full_table_button.configure(text='Wykrycia ▴' if self.full_table_open else 'Wykrycia ▾')
    def apply_dial(self):
        try:
            frequency=float(self.dial.get())
            if not MIN_RF<=frequency<=MAX_RF:raise ValueError('RF odsłuchu: 0,5–1766 MHz.')
            if self.context and self.thread and self.thread.is_alive():
                center,focus,held=self.context
                if not abs(frequency-center)<400000:raise ValueError('RF poza odbieranym fragmentem. Stop, a następnie wybierz częstotliwość w widmie.')
                self.manual_dial=(center,focus,frequency)
            else:self.manual_dial=None
            self.update_mode()
        except ValueError as e:self.status.set(str(e))
    def transfer(self,forced=None):
        from hf_modes import resolve
        selected=self.table.selection() if self.table_open else ()
        if len(selected)>1:
            self.status.set('Wybierz jedno wykrycie do przekazania.');return
        detection=self.lookup.get(selected[0]) if selected else None
        try:
            frequency=float(detection['frequency'] if detection else self.dial.get())
            mode,dial,_=resolve(self.mode.get(),frequency,peak=detection is not None)
            recognised=self.auto.override(frequency) if detection is None else None
            if recognised:mode,dial=recognised.mode,recognised.tune
            if self.scan_channel and detection is None:
                mode,dial=self.scan_channel['mode'],self.scan_channel['frequency']
        except ValueError as e:self.status.set(str(e));return
        if forced:mode,dial=forced
        elif mode not in DECODERS and detection is None and not self.scan_channel:
            # Voice mode or nothing chosen: recognise the signal first, then pick the decoder.
            self.identify_and_decode();return
        if mode not in DECODERS:
            if self.set_frequency(dial):
                self.status.set(f'Odsłuch {mode} w skanerze · {dial/1e6:.6f} MHz.')
            return
        if self.on_decoder is None:self.status.set('Dekoder dostępny po otwarciu skanera z głównego programu.');return
        receiving=bool(self.thread and self.thread.is_alive())
        radio=dict({k:v.get() for k,v in self.vars.items()},source=self.source.get(),**self.rsp.config())
        if self.reference and detection is None and dial==self.reference.get('dial_hz',self.reference['frequency']):
            radio['station']=self.reference
        if receiving:
            radio.update(source=self.running_source,start_live=True)
        if self.context and receiving and radio['source'].startswith(('RTL','SDRplay')):
            center=self.context[0]
            if abs(dial-center)<RATE*.4:
                radio.update(center=center,capture_rate=RATE)
        if radio['source'].startswith('Malahit') and not receiving:
            try:radio.update(source='Malahit / stereo I/Q',rate=int(self.malahit_rate.get()),center=float(self.malahit_center.get().replace(',','.'))*1e6,device=self.input_devices.get(self.input_name.get()),swap=self.malahit_swap.get())
            except ValueError:self.status.set('Uzupełnij próbkowanie i RF środka Malahita.');return
        if receiving:
            active=self.active_cfg
            for key in ('gain','index','ppm','biastee'):
                if key in active:radio[key]=active[key]
            for key,value in active.items():
                if key.startswith('rsp_'):radio[key]=value
            if radio['source'].startswith('Malahit'):
                radio['source']='Malahit / stereo I/Q'
                for key in ('center','rate','device','swap'):
                    if key in active:radio[key]=active[key]
        self.handoff_token+=1;token=self.handoff_token;deadline=time.monotonic()+8
        if receiving:
            self.pending_reference=None;self.stop.set();self.status.set('Zatrzymywanie skanera i przekazywanie ustawień do dekodera…')
        def ready():
            if self.closed or token!=self.handoff_token:return
            if self.thread and self.thread.is_alive():
                if time.monotonic()>deadline:self.status.set('Nie zakończono skanowania; ustawienia nie zostały przekazane.');return
                self.w.after(50,ready);return
            if self.on_decoder(mode,dial,radio):
                if receiving:self.status.set(f'Odbiór przekazany do dekodera · {dial/1e6:.6f} MHz.')
                else:self.status.set('Dekoder ustawiony na tej samej częstotliwości. Naciśnij Start w oknie dekodera.')
            else:self.status.set('Dekoder nie przejął odbiornika. Zatrzymaj odbiór w pozostałych oknach i spróbuj ponownie.')
        ready()
    def identify_and_decode(self):
        """Dekoduj without a digital mode: listen ~2 s, recognise the emission, hand it on."""
        if not (self.thread and self.thread.is_alive() and not self.stop.is_set()):
            self.status.set('Dekoduj rozpoznaje emisję z odbieranego sygnału: kliknij „Start odbioru”, dostrój do sygnału '
                            '(kliknij go na widmie) i naciśnij Dekoduj.');return
        if self.auto.oneshot is not None:return
        button=self.decoder_button
        def finish():
            try:button.configure(state='normal')
            except tk.TclError:return
            self.update_mode()
        def done(found,dial):
            if self.closed:return
            finish()
            if found.mode in DECODERS:
                self.status.set(f'Rozpoznano: {found.label} → dekoder {found.mode}.')
                self.transfer(forced=(found.mode,found.tune))
            elif found.label.startswith('brak'):
                self.status.set('Nie rozpoznano emisji – brak wyraźnego sygnału przy tej częstotliwości. '
                                'Kliknij sygnał na widmie, żeby dostroić dokładnie, i naciśnij Dekoduj jeszcze raz.')
            else:
                if self.mode.get()!='Auto' and found.mode!=self.mode.get():self.mode.set(found.mode)
                if found.listened and abs(found.tune-dial)>=1:self.set_frequency(found.tune,show_fragment=False,from_auto=True)
                self.status.set(f'Rozpoznano: {found.label}. To emisja do słuchania ({found.mode}) – słychać ją teraz, '
                                'osobny dekoder nie jest potrzebny.')
        def timeout():
            if self.auto.oneshot is done:
                self.auto.cancel();finish()
                self.status.set('Nie udało się posłuchać sygnału. W trybie Skanuj przełącz na Słuchaj i spróbuj ponownie.')
        if not self.auto.identify(done):
            self.status.set('Nie można teraz rozpoznać sygnału – spróbuj po chwili.');return
        if self.auto.oneshot is done:
            button.configure(text='Rozpoznaję…',state='disabled')
            self.status.set('Dekoduj: rozpoznaję emisję (ok. 2 s)…')
            self.w.after(8000,timeout)
    def layout_panes(self):
        self.layout_timer=None
        if self.closed or len(self.pane.panes())<2:return
        controls=self.spectrum.controls
        mode='full' if self.full else 'normal'
        if controls.panel.winfo_manager():mode+='-options'
        self.layout.apply(mode,[.70 if self.full else .62],
                          minimums=(controls.minimum_plot_pane_height(self.pane),),
                          required_minimums=(controls.minimum_plot_pane_height(self.pane,100),))
    def schedule_layout(self):
        if self.closed:return
        if self.layout_timer is not None:self.w.after_cancel(self.layout_timer)
        self.layout_timer=self.w.after_idle(self.layout_panes)
    def toggle_full(self,value=None):
        value=not self.full if value is None else bool(value)
        if value==self.full:return
        if not value:self.full_view.set(False)
        self.layout.capture();self.full=value
        self.full_table_open=False
        self.panels.set_full(value);self.settings_open=self.panels.receiver_open;self.sync_table()
        if value:self.full_view.set(True)
        self.w.attributes('-fullscreen',value);self.expand_button.configure(text='Przywróć · Esc' if value else 'Pełne widmo · F11')
        self.w.update_idletasks();self.redraw()
    def start(self,fixed=None,channels=None):
        if self.thread and self.thread.is_alive():return
        self.scan_channel=None
        if fixed is None:self.favorite=None
        if channels and self.source.get().startswith('Malahit'):
            self.status.set('Skanowanie listy wymaga odbiornika z automatycznym przestrajaniem.')
            return
        if self.source.get().startswith('Malahit'):return self.start_malahit(fixed)
        if not self.available():self.status.set('Zatrzymaj odbiór w pozostałych oknach przed użyciem RTL-SDR.');return
        try:
            values={k:v.get() for k,v in self.vars.items()}
            values['hold']=self.hold.get()
            if channels:
                values['low']=max(MIN_RF,min(row['frequency'] for row in channels)-10000)
                values['high']=min(MAX_RF,max(row['frequency'] for row in channels)+10000)
            cfg=validate(values)
            cfg.update(source=self.source.get(),**self.rsp.config())
            from hf_scan import centers
            if channels:
                cfg['channels']=tuple(channels)
            elif fixed is None:centers(cfg)
            if fixed is not None:
                cfg['scan_low'],cfg['scan_high']=cfg['low'],cfg['high']
                if not MIN_RF<=fixed<=MAX_RF:raise ValueError('Wybierz częstotliwość 0,5–1766 MHz.')
                cfg['fixed']=tuner_center(fixed+125000);cfg['low']=max(MIN_RF,fixed-50000);cfg['high']=min(MAX_RF,fixed+50000)
                cfg['target']=fixed
        except ValueError as e:self.status.set(str(e));return
        record_audio=self.record_audio.get() and cfg['hold'] and fixed is None
        from hf_panorama import History
        low,high=cfg.get('scan_low',cfg['low']),cfg.get('scan_high',cfg['high'])
        if self.scan_history is None or (self.scan_history.low,self.scan_history.high)!=(low,high):self.scan_history=History(low,high)
        self.spectrum.panorama=self.scan_history.snapshot()
        if fixed is None:
            self.scan_view.set('Całe pasmo')
        else:self.scan_view.set('Fragment')
        self.spectrum.wide=self.scan_view.get()=='Całe pasmo'
        self.tuning.clear();self.tune_target=fixed
        self.stop.clear();self.resume.clear();self.force_hold.clear();self.detections.ignored=[];self.active_cfg=cfg;self.context=None;self.manual_dial=None;self.update_mode()
        self.health.reset()
        last_history=0.
        def preview(z,center):
            nonlocal last_history
            now=time.monotonic()
            with self.lock:
                if self.scan_history is not None and now-last_history>=.2:
                    self.scan_history.feed(z,center)
                    last_history=now
                self.preview=(z,center)
        def cycle_start():
            with self.lock:self.scan_history.begin_sweep()
        def worker():
            from hf_audio import Session
            from hf_recording import Clips,folder
            def settings():
                with self.lock:return self.audio_snapshot
            recorder=Clips(folder(),lambda message:self.emit('clip',message)) if record_audio else None
            audio=Session(settings,lambda error:self.emit('audio_error',error),telemetry=lambda data:self.emit('audio_level',data),
                          recorder=recorder,rds_report=lambda *values:self.emit('rds',values),
                          audio_rows=lambda rows,mode:self.spectrogram_on and self.emit('audio_rows',rows))
            last_context=None;active=False
            def activity(value):
                nonlocal active
                active=value
            def observe(z,center,held,focus,channel=None):
                nonlocal last_context
                self.health.feed(z)
                if held:self.auto.feed(z,center)
                context=(center,focus,held)
                if (context,channel)!=last_context:
                    self.emit('channel_focus',(context,channel));last_context=(context,channel)
                audio.feed(z,center,held,focus,channel,record=active)
            try:
                from rtl_scan_stream import scanner_stream
                with scanner_stream(cfg['source']) as stream:
                    sweep(cfg,self.stop,self.resume,self.force_hold,preview,lambda h:self.emit('hit',h),lambda s:self.emit('status',s),lambda s:self.emit('log',s),stream=stream,observe=observe,cycle_start=cycle_start,tuning=self.tuning,on_activity=activity if recorder else None)
            except Exception as e:self.emit('status','Błąd RTL-SDR: '+str(e))
            finally:audio.close();self.stop.set();self.emit('done',None)
        self.running_source=self.source.get()
        # Let the recorder finish the WAV if the user closes the application.
        self.thread=threading.Thread(target=worker,daemon=not record_audio);self.thread.start()
        if fixed is not None:self.auto.reset();self.auto.schedule(1500)
    def start_malahit(self,fixed=None):
        import math
        self.tune_target=None;self.tuning.clear()
        if not self.available():self.status.set('Zatrzymaj odbiór w pozostałych oknach.');return
        try:
            center=float(self.malahit_center.get().replace(',','.'))*1e6;rate=int(self.malahit_rate.get());threshold=float(self.vars['threshold'].get())
            target=center if fixed is None else float(fixed)
            if not math.isfinite(center) or not MIN_RF<=center<=MAX_RF:raise ValueError('Wpisz poprawny środek RF w MHz, taki jak na radiu.')
            if rate not in (48000,96000,192000) or not math.isfinite(threshold) or not 3<=threshold<=60:raise ValueError('I/Q: 48000, 96000 lub 192000 Hz; próg 3–60 dB.')
            if self.input_name.get() not in self.input_devices:raise ValueError('Wybierz wejście stereo I/Q Malahita.')
            if not math.isfinite(target) or abs(target-center)>=rate*.4:raise ValueError('Poza wejściem I/Q: ustaw częstotliwość na radiu i wpisz ten sam RF środka w panelu Malahita.')
        except (ValueError,OverflowError) as e:self.status.set(str(e));return
        cfg=dict(center=center,rate=rate,threshold=threshold,device=self.input_devices[self.input_name.get()],swap=self.malahit_swap.get(),log=lambda s:self.emit('log',s))
        self.stop.clear();self.resume.clear();self.force_hold.clear();self.detections.ignored=[]
        self.active_cfg=cfg;self.context=(center,center,True);self.manual_dial=(center,center,target);self.dial.set(str(target));self.running_source=self.source.get()
        self.scan_view.set('Fragment');self.spectrum.panorama=None;self.update_mode()
        self.health.reset()
        self.status.set(f'Malahit: ustaw ręcznie {center/1e6:.6f} MHz na radiu. Odbiór I/Q {rate/1000:g} kS/s, bez automatycznego przestrajania.')
        def worker():
            from hf_audio import Session
            from malahit_scan import monitor
            def settings():
                with self.lock:return self.audio_snapshot
            audio=Session(settings,lambda s:self.emit('audio_error',s),telemetry=lambda x:self.emit('audio_level',x),
                          rate=rate,rds_report=lambda *values:self.emit('rds',values),
                          audio_rows=lambda rows,mode:self.spectrogram_on and self.emit('audio_rows',rows))
            def preview(z,c,r):
                self.health.feed(z);self.auto.feed(z,c)
                with self.lock:self.preview=(z,c,r)
            try:monitor(cfg,self.stop,preview,lambda h:self.emit('hit',h),audio)
            except Exception as e:self.emit('status','Błąd wejścia Malahit I/Q: '+str(e))
            finally:audio.close();self.stop.set();self.emit('done',None)
        self.thread=threading.Thread(target=worker,daemon=True);self.thread.start()
        self.auto.reset();self.auto.schedule(1500)
    def build_result_panel(self,workspace):
        """Radio: what the decoder of a mesh / APRS network receives, under the spectrum."""
        self.dab_parent=workspace;self.dab_panel=None
        self.result_title=tk.StringVar(value='Wynik')
        self.result_frame=ttk.LabelFrame(workspace,text='Wynik',padding=6)
        top=ttk.Frame(self.result_frame);top.pack(fill='x')
        ttk.Label(top,textvariable=self.result_title,style='MainMuted.TLabel').pack(side='left')
        ttk.Button(top,text='Wyczyść',command=self.clear_results).pack(side='right')
        ttk.Button(top,text='Rozmowa, mapa, węzły…',command=lambda:self.on_mesh_show() if self.on_mesh_show else None).pack(side='right',padx=6)
        import chat_columns
        self.result_split=chat_columns.SplitSwitch(top)
        chat_columns.listen(self.relayout_results)
        self.result_body=ttk.Frame(self.result_frame);self.result_body.pack(fill='both',expand=True)
        self.result_body.bind('<Configure>',lambda e:self.layout_results(),add='+')
        self.result_rows=[]      # (values, network) newest first, for re-layout
        self.result_networks=[]  # networks with own lists
        self.result_trees={}     # network or None -> (frame, tree, header)
        self.result_narrow=None
        self.result_tree=self.make_result_tree(None)
        self.layout_results()
    def make_result_tree(self,network):
        """One result list: shared (network None) or for one network with a coloured header (UX53-r33)."""
        import chat_columns
        from ui_theme import palette
        if network is None:frame=ttk.Frame(self.result_body);header=None
        else:
            frame=tk.Frame(self.result_body,highlightthickness=1,highlightbackground=chat_columns.color(network))
            header=chat_columns.Header(frame,network);header.pack(fill='x')
        inner=ttk.Frame(frame);inner.pack(fill='both',expand=True)
        columns=(('time','Czas',70),('sender','Nadawca',150),('channel','Kanał',110),('kind','Typ',130),('text','Treść',520),('network','Sieć',96))
        if network is not None:columns=(('time','Czas',64),('sender','Nadawca',120),('channel','Kanał',90),('text','Treść',300))
        tree=ttk.Treeview(inner,columns=[c for c,_,_ in columns],show='headings',height=7)
        for column,title,width in columns:
            tree.heading(column,text=title);tree.column(column,width=width,stretch=column=='text')
        if network is None:tree.configure(displaycolumns=('time','network','sender','channel','kind','text'))
        for net in chat_columns.ORDER:
            tree.tag_configure('net-'+net,background=chat_columns.tint(net,palette()['panel']))
        scroll=ttk.Scrollbar(inner,command=tree.yview);tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');tree.pack(fill='both',expand=True)
        self.result_trees[network]=(frame,tree,header)
        return tree
    def result_values(self,row,network):
        time_text,sender,channel,kind,text,net=row
        if network is None:
            import chat_columns
            return (time_text,sender,channel,kind,text,chat_columns.label(net) if net else '—')
        return (time_text,sender,channel,text)
    def insert_result(self,row,at='0'):
        from ui_theme import sender_color
        net=row[5]
        network=net if net in self.result_networks else None
        tree=self.result_trees[network][1]
        tag='sender-'+str(row[1])
        tree.tag_configure(tag,foreground=sender_color(row[1]))
        tags=(tag,) if network else (tag,'net-'+net) if net else (tag,)
        tree.insert('',at,values=self.result_values(row,network),tags=tags)
        rows=tree.get_children()
        if len(rows)>500:tree.delete(*rows[500:])
        if network and self.result_trees[network][2]:
            self.result_trees[network][2].count(sum(1 for r in self.result_rows if r[5]==network))
    def wanted_result_networks(self):
        import chat_columns
        nets={r[5] for r in self.result_rows if r[5]}
        return chat_columns.ordered(nets) if chat_columns.mode()==chat_columns.APART and len(nets)>=2 else []
    def relayout_results(self):
        if not self.result_frame.winfo_exists():return
        self.result_networks=[]
        self.layout_results(force=True)
    def layout_results(self,force=False):
        import chat_columns
        wanted=self.wanted_result_networks()
        width=self.result_body.winfo_width()
        narrow=width>1 and width<chat_columns.NARROW
        if wanted==self.result_networks and narrow==self.result_narrow and not force:return
        changed=wanted!=self.result_networks or force
        self.result_networks=wanted;self.result_narrow=narrow
        for network in wanted:
            if network not in self.result_trees:self.make_result_tree(network)
        for frame,_,_ in self.result_trees.values():frame.grid_forget()
        body=self.result_body
        for index in range(8):body.columnconfigure(index,weight=0,uniform='');body.rowconfigure(index,weight=0,uniform='')
        shown=wanted or [None]
        for index,network in enumerate(shown):
            frame=self.result_trees[network][0]
            if narrow:frame.grid(row=index,column=0,sticky='nsew',pady=(0 if index==0 else 4,0));body.rowconfigure(index,weight=1,uniform='res');body.columnconfigure(0,weight=1)
            else:frame.grid(row=0,column=index,sticky='nsew',padx=(0 if index==0 else 6,0));body.columnconfigure(index,weight=1,uniform='res');body.rowconfigure(0,weight=1)
        if len({r[5] for r in self.result_rows if r[5]})>=2:
            if not self.result_split.winfo_manager():self.result_split.pack(side='right',padx=6)
        elif self.result_split.winfo_manager():self.result_split.pack_forget()
        if changed:
            for _,tree,_ in self.result_trees.values():tree.delete(*tree.get_children())
            for row in reversed(self.result_rows):self.insert_result(row)
    def clear_results(self):
        self.result_rows.clear()
        for _,tree,header in self.result_trees.values():
            tree.delete(*tree.get_children())
        self.layout_results(force=True)
    def mesh_started(self,label):
        self.mesh_label=label
        self.result_title.set(f'{label} · dekodowanie działa — ramki pojawiają się tu na bieżąco')
        if not self.result_frame.winfo_manager():self.result_frame.pack(side='bottom',fill='both',before=self.pane)
        self.receiver_state.set(f'● {label}')
        self.status.set(f'{label}: odbiór i dekodowanie działają. Stop zatrzymuje odbiór.')
    def show_mesh_result(self,time_text,sender,channel,kind,text,network=None):
        if not hasattr(self,'result_tree'):return
        if not self.result_frame.winfo_manager():self.result_frame.pack(side='bottom',fill='both',before=self.pane)
        row=(time_text,sender,channel,kind,' '.join(str(text).split())[:300],network)
        self.result_rows.insert(0,row)
        del self.result_rows[1000:]
        before=list(self.result_networks)
        self.layout_results()
        if self.result_networks==before:self.insert_result(row)
    def mesh_finished(self,reason=''):
        if not self.mesh_label:return
        reason=str(reason or '').strip()
        problem=reason if any(w in reason.lower() for w in ('nie odpowiada','błąd')) else ''
        self.result_title.set(f'{self.mesh_label} · odbiór zatrzymany'+(f' — {problem}' if problem else ''))
        if problem:self.status.set(problem)
        self.receiver_state.set('● Gotowy');self.mesh_label=None
    def stop_rx(self):
        if self.dab_active() and not (self.thread and self.thread.is_alive()):
            self.dab_panel.stop();self.status.set('DAB+ zatrzymany.');return
        if self.mesh_label and self.on_mesh_stop and not (self.thread and self.thread.is_alive()):
            self.on_mesh_stop();self.status.set('Zatrzymywanie odbioru sieci…');return
        self.stop_scan()
    def stop_scan(self):self.handoff_token+=1;self.pending_reference=None;self.stop.set();self.status.set('Zatrzymywanie odbiornika…')
    def watch(self):
        rows=[self.lookup[k] for k in self.table.selection() if k in self.lookup]
        if self.thread and self.thread.is_alive():self.status.set('Najpierw Stop; następnie Obserwuj wybraną.');return
        if rows:self.start(rows[0]['frequency'])
    def tune(self,hz):
        if self.spectrum.latest:
            target=(self.spectrum.display_center or self.spectrum.latest[2]['frequency'])+hz
            self.set_frequency(target)
    def set_preview_range(self,custom=False):
        presets={'25 kHz':25000,'100 kHz':100000,'250 kHz':250000,'Całe':None}
        choice='Własne' if custom else self.preview_range.get()
        if choice=='Własne':
            try:
                span=int(self.custom_span.get())
                if span<1000:raise ValueError()
            except ValueError:
                self.status.set('Wpisz szerokość widma w Hz (co najmniej 1000 Hz).')
                return
        else:span=presets[choice]
        self.preview_range.set(choice)
        self.spectrum.view_span=span
        self.spectrum.controls.full_view()
        self.redraw()
    def set_frequency(self,target,show_fragment=True,from_auto=False):
        import math
        if not math.isfinite(target) or not MIN_RF<=target<=MAX_RF:self.status.set('Częstotliwość poza zakresem odbiornika.');return False
        if self.profile=='AM lotnicze' and not 118000000<=target<137000000:
            self.status.set('Pasmo lotnicze VHF: 118–136,992 MHz.');return False
        self.scan_channel=None
        if self.favorite and target!=self.favorite['frequency']:self.favorite=None
        if self.thread and self.thread.is_alive():
            if self.stop.is_set():
                self.pending_reference=self.favorite or dict(frequency=target,mode=self.mode.get(),name='Odsłuch')
                self.dial.set(str(round(target)));self.update_mode();return True
            if self.source.get().startswith('Malahit'):
                center,focus,held=self.context
                if abs(target-center)>=int(self.malahit_rate.get())*.4:self.status.set('Poza dostępnym I/Q; przestrój Malahita ręcznie.');return False
                self.manual_dial=(center,focus,target)
            else:
                self.tune_target=target;self.tuning.request(target)
                if self.context:
                    center,_,_=self.context;self.manual_dial=(center,target,target)
            self.dial.set(str(round(target)));self.update_mode()
            if show_fragment:self.scan_view.set('Fragment')
            if not from_auto:self.auto.schedule()
            self.redraw();return True
        self.dial.set(str(round(target)));self.update_mode();self.start(target);return bool(self.thread and self.thread.is_alive())
    def resume_scan(self):
        self.scan_channel=None;self.favorite=None
        self.tune_target=None;self.manual_dial=None;self.tuning.clear();self.resume.set()
        if self.scan_history:self.scan_view.set('Całe pasmo');self.redraw()
    def remove(self,all_rows=False):
        rows=list(self.detections.rows) if all_rows else [self.lookup[k] for k in self.table.selection() if k in self.lookup]
        self.detections.remove(rows);self.dirty=True;self.save();self.fill_table();self.redraw()
    def save(self):
        if not self.dirty:return
        try:self.detections.save();self.dirty=False;self.last_save=time.monotonic()
        except (OSError,ValueError) as e:self.status.set('Nie zapisano wykryć: '+str(e));self.last_save=time.monotonic()
    def show_log(self):
        w=tk.Toplevel(self.w);w.title('Skaner KF — log RTL');w.geometry('850x450')
        text=tk.Text(w,wrap='word');text.pack(fill='both',expand=True);text.insert('end',''.join(self.logs) or 'Brak komunikatów RTL.');text.configure(state='disabled')
    def open_clips(self):
        import os,subprocess,sys
        from hf_recording import folder
        path=folder()
        try:
            path.mkdir(parents=True,exist_ok=True)
            if os.name=='nt':os.startfile(str(path))
            else:subprocess.Popen(['open' if sys.platform=='darwin' else 'xdg-open',str(path)])
        except OSError as error:self.clip_status.set(f'Nie można otworzyć folderu klipów: {error}')

    def fill_table(self):
        selected=[self.lookup[k] for k in self.table.selection() if k in self.lookup];self.lookup={}
        self.table.delete(*self.table.get_children())
        from hf_modes import suggestion
        for i,r in enumerate(self.detections.rows):
            key=str(i);self.lookup[key]=r
            self.table.insert('','end',iid=key,tags=('odd' if i%2 else 'even',),values=(
                f"{r['frequency']/1e6:.6f}",suggestion(r['frequency'])[0],round(r['high']-r['low']),
                round(r['above_noise'],1),round(r['level'],1),r['count'],time.strftime('%d.%m %H:%M:%S',time.localtime(r['last']))))
            if any(r is s for s in selected):self.table.selection_add(key)
    def markers(self,canvas,c,low,high,xpos,top,bottom):
        self.reference_targets=[]
        self.detection_targets=[];self.detection_labels=[]
        self.filter_edges=[]
        visible=self.spectrum.controls.variables['markers'].get()
        light=palette() is LIGHT
        def mark_line(x,plot_color,waterfall_color,**options):
            canvas.create_line(x,top,x,bottom,fill=plot_color if light else waterfall_color,**options)
        def caption_color(plot_color,waterfall_color):
            return plot_color if light else waterfall_color
        left,right=xpos(low),xpos(high)
        plot_bottom=self.spectrum.plot.split or bottom
        occupied=[]
        def caption(x,y,label,color,tag):
            if y>=plot_bottom-12:return
            item=canvas.create_text(x+3,y,anchor='nw',text=label,fill=color,tags=(tag,'hf-caption'))
            box=canvas.bbox(item)
            if box[2]>right:
                canvas.move(item,right-box[2]-2,0)
                box=canvas.bbox(item)
            if box[0]<left or box[3]>plot_bottom-12 or any(
                box[0]<old[2]+5 and box[2]+5>old[0] and box[1]<old[3]+2 and box[3]+2>old[1]
                for old in occupied
            ):
                canvas.delete(item)
                return
            occupied.append(box)
            return box
        if visible and self.radio:
            import bandplan
            for segment in bandplan.segments_between(c['frequency']+low,c['frequency']+high):
                a=xpos(max(low,segment['low']-c['frequency']));b=xpos(min(high,segment['high']-c['frequency']))
                color=bandplan.KIND_COLORS.get(segment['kind'],'#888888')
                canvas.create_rectangle(a,top,b,top+5,fill=color,outline='',tags='hf-plan')
                if b-a>60:caption(a,top+6,bandplan.KIND_LABELS[segment['kind']],color,'hf-plan')
        if visible and (self.known.get() or self.favorite_markers.get()):
            from hf_catalog import entries
            catalog=self.labelled(entries(self.known_group.get(),c['frequency']+low,c['frequency']+high)) if self.known.get() else []
            favorites=[row for row in self.favorites.rows if low<=row['frequency']-c['frequency']<=high] if self.favorite_markers.get() else []
            dense=len(catalog)*125>2*(right-left)
            for r in sorted([*favorites,*catalog],key=lambda row:row['frequency']):
                x=xpos(r['frequency']-c['frequency'])
                favorite='bandwidth' in r
                tag='hf-favorite' if favorite else 'hf-reference'
                if favorite:
                    canvas.create_polygon(x-4,top+3,x+4,top+3,x,top+11,
                                          fill=caption_color('#6c4ba3','#e0aaff'),outline='',tags=tag)
                    self.reference_targets.append((r,(x-6,top,x+6,top+14)))
                    continue
                if dense:
                    tick_end=min(top+11,plot_bottom)
                    canvas.create_line(x,top,x,tick_end,fill=caption_color('#346b3f','#8fe5a0'),tags=tag)
                    self.reference_targets.append((r,(x-6,top,x+6,tick_end+3)))
                    continue
                self.reference_targets.append((r,(x-6,top,x+6,bottom)))
                mark_line(x,'#346b3f','#8fe5a0',dash=(2,7),tags=tag)
                label=f"{r['name']} · {r['frequency']/1e6:.6f} · {r['mode']}"
                for y in (top+55,top+77):
                    box=caption(x,y,label,caption_color('#346b3f','#8fe5a0'),tag)
                    if box:
                        self.reference_targets.append((r,box))
                        break
        selected={id(self.lookup[k]) for k in self.table.selection() if k in self.lookup}
        detections=self.detections.rows if visible and self.detection_markers.get() else ()
        for r in sorted(detections,key=lambda r:(id(r) not in selected,r['frequency'])):
            hz=r['frequency']-c['frequency']
            if not low<=hz<=high:continue
            chosen=id(r) in selected;x=xpos(hz)
            self.detection_targets.append((x,r))
            plot_color,waterfall_color=('#8b2f75','#ff78d6') if chosen else ('#805400','#ffd760')
            mark_line(x,plot_color,waterfall_color,dash=(3,4),width=2 if chosen else 1,tags='hf-marker')
            box=caption(x,top+15,f"{r['frequency']/1e6:.6f}",
                        caption_color(plot_color,waterfall_color),'hf-marker')
            if box:self.detection_labels.append((r,box))
        from hf_modes import passband
        try:mode,dial,bandwidth=self.filter_spec()
        except ValueError:return
        lower,upper=passband(mode,bandwidth)
        offset=dial-c['frequency']
        a,b=max(low,offset+lower),min(high,offset+upper)
        if a<b and self.spectrum.controls.variables['passband'].get():
            canvas.create_rectangle(xpos(a),top,xpos(b),bottom,outline='',fill=scope_palette()['passband'],stipple='gray12',tags='hf-passband')
        if not visible:return
        for edge in (lower,upper):
            edge_offset=offset+edge
            if low<=edge_offset<=high:
                x=xpos(edge_offset)
                mark_line(x,'#437c82','#62c6d0',dash=(4,4),tags='hf-filter')
                if not self.scan_channel and abs(x-xpos(offset))>10:
                    self.filter_edges.append((x,top,bottom,dial,mode,edge/bandwidth))
        if low<=offset<=high:
            mark_line(xpos(offset),'#087e8b','#82f5ff',width=2,tags='hf-receiver')
            caption(xpos(offset),top+36,f'{mode} · filtr {bandwidth:g} Hz',
                    caption_color('#087e8b','#82f5ff'),'hf-receiver')
        canvas.tag_raise('hf-caption')

    @staticmethod
    def nearest_marker(targets,x,radius=6):
        nearest=min(targets,key=lambda target:abs(target[0]-x),default=None)
        return nearest[1] if nearest and abs(nearest[0]-x)<=radius else None

    @staticmethod
    def detection_caption(row):
        return (f"Wykrycie · {row['frequency']/1e6:.6f} MHz · "
                f"{row['above_noise']:.1f} dB nad szumem · {row['count']}×")

    def inspect_spectrum_marker(self,event):
        if not self.spectrum.controls.variables['markers'].get():return
        reference=self.reference_at(event,labels_only=True)
        row=None
        if self.detection_markers.get():
            row=next((row for row,(left,top,right,bottom) in self.detection_labels
                      if left<=event.x<=right and top<=event.y<=bottom),None)
            if not row and not reference:row=self.nearest_marker(self.detection_targets,event.x)
        if row:self.marker_info.set(self.detection_caption(row))
        else:
            reference=reference or self.reference_at(event)
            self.marker_info.set(f"{reference['frequency']/1e6:.6f} MHz · {reference['name']} · {reference['mode']}"
                                 if reference else self.marker_hint)

    def favorite_at_cursor(self,event):
        for row,(left,top,right,bottom) in self.reference_targets:
            if 'bandwidth' in row and left<=event.x<=right and top<=event.y<=bottom:
                return f"{row['name'][:48]} · {row['mode']}"
        return None

    def filter_spec(self):
        from hf_modes import listen_bandwidth,passband,resolve
        frequency=float(self.dial.get())
        if self.scan_channel:
            row=self.scan_channel
            return row['mode'],row['frequency'],row['bandwidth']
        mode,dial,_=resolve(self.mode.get(),frequency)
        if self.tune_target is not None or self.manual_dial:dial=frequency
        width=listen_bandwidth(mode,dial,self.favorite,self.receive_filter_adjustment(mode),self.filter_preset.get())
        low,high=passband(mode,width)
        return mode,dial,round(high-low)

    def resize_filter(self,mode,width):
        from hf_modes import filter_limits

        low,high=filter_limits(mode)
        width=max(low,min(high,round(width)))
        if mode==self.custom_filter_mode:
            self.custom_filter_widths[mode].set(str(width))
            self.custom_filter_text.set(str(width))
            self.custom_filter_feedback.set('')
        else:
            self.filter_adjustment=(mode,width)
        self.update_mode()

    def reset_filter(self):
        if self.scan_channel:
            self.status.set('Szerokość kanału skanowanej listy zmienisz w Ulubionych.')
            return
        if self.profile=='AM lotnicze':
            self.am_filter.set('6 kHz');self.set_air_filter()
        else:
            self.filter_preset.set('Domyślny');self.select_filter_preset()
    def draw_overview(self):
        if self.closed or self.profile:return
        self.overview_hits=[]
        c=self.overview;c.delete('all');w=max(100,c.winfo_width())
        light=palette() is LIGHT
        colors=scope_palette()
        c.configure(background=colors['plot'])
        try:low,high=float(self.vars['low'].get()),float(self.vars['high'].get())
        except ValueError:return
        if not high>low:return
        c.create_text(6,10,anchor='w',text=f'Zapisane wykrycia całego zakresu: {low/1e6:.3f}–{high/1e6:.3f} MHz',
                      fill=colors['label'])
        if not self.spectrum.controls.variables['markers'].get():return
        if self.known.get():
            from hf_catalog import entries
            for r in self.labelled(entries(self.known_group.get(),low,high)):
                x=10+(r['frequency']-low)/(high-low)*(w-20);c.create_line(x,25,x,52,fill='#346b3f' if light else '#8fe5a0',dash=(2,4),tags='hf-reference')
        if self.detection_markers.get():
            for key,r in self.lookup.items():
                if low<=r['frequency']<=high:
                    x=10+(r['frequency']-low)/(high-low)*(w-20);c.create_line(x,25,x,52,fill='#805400' if light else '#ffd760',width=2);self.overview_hits.append((x,key))
    def overview_key(self,event):
        return self.nearest_marker(getattr(self,'overview_hits',[]),event.x,10)

    def pick_overview(self,event):
        key=self.overview_key(event)
        if key in self.lookup:
            self.toggle_table(True)
            self.table.selection_set(key);self.table.see(key);self.redraw()

    def inspect_overview(self,event):
        row=self.lookup.get(self.overview_key(event)) if event.y>=25 else None
        self.marker_info.set(self.detection_caption(row) if row else self.marker_hint)
    def clear_scan_history(self):
        from hf_panorama import History
        with self.lock:
            if self.scan_history:
                self.scan_history=History(self.scan_history.low,self.scan_history.high);self.scan_history.begin_sweep()
                self.spectrum.panorama=self.scan_history.snapshot()
        self.redraw()
    def sync_spectrum_view(self):
        held=bool(self.context and self.context[2])
        self.spectrum.wide=self.scan_view.get()=='Całe pasmo' and not held
    def redraw(self):
        self.sync_spectrum_view()
        self.spectrum.draw()
        self.draw_overview()
    def markers_changed(self,*_):
        visible=self.spectrum.controls.variables['markers'].get()
        self.marker_hint=('Wykrycia: złote · katalog: zielony · najedź na znacznik, aby odczytać szczegóły'
                          if visible else 'Znaczniki ukryte')
        self.marker_info.set(self.marker_hint)
        if not visible:
            self.reference_targets.clear()
            self.detection_targets.clear()
            self.detection_labels.clear()
            self.filter_edges.clear()
        self.draw_overview()
    def labelled(self,rows):
        from spectrum_labels import visible
        return visible(rows,self.label_settings,self.home_position)
    def labels_changed(self):
        import station_data
        self.label_settings=self.label_menu.settings;self.home_position=station_data.home()
        self.redraw()
    def ask_home(self):
        if getattr(self,'band_tree',None) is not None:self.band_tree.ask_home();return
        from tkinter import simpledialog,messagebox
        import station_data
        value=simpledialog.askstring('Moja lokalizacja','Lokator QTH (np. KO02MD) albo szerokość, długość (np. 52.23, 21.01).',parent=self.w)
        if value is None:return
        position=station_data.parse_position(value) if value.strip() else None
        if value.strip() and position is None:
            messagebox.showerror('Moja lokalizacja','Nie rozpoznano lokatora ani współrzędnych.',parent=self.w);return
        station_data.set_home(position);self.labels_changed()
    def reference_at(self,event,labels_only=False):
        if not self.spectrum.controls.variables['markers'].get():return None
        targets=[(row,box) for row,box in self.reference_targets
                 if (self.favorite_markers.get() if 'bandwidth' in row else self.known.get())
                 and box[0]<=event.x<=box[2] and box[1]<=event.y<=box[3]]
        if labels_only:targets=[(row,box) for row,box in targets if box[2]-box[0]>12]
        best=min(targets,key=lambda target:(target[1][2]-target[1][0]<=12,
                 'bandwidth' not in target[0],abs((target[1][0]+target[1][2])/2-event.x)),default=None)
        return best[0] if best else None

    def click_spectrum(self,event):
        row=self.reference_at(event)
        if row:
            self.use_reference(row)
            return 'break'
        self.spectrum.tune(event)
    def use_reference(self,row):
        previous=self.favorite
        previous_filter=self.filter_adjustment
        previous_reference=self.reference
        previous_mode=self.mode.get()
        target=row.get('dial_hz',row['frequency'])
        self.reference=row
        if 'step' in row:self.frequency_bar.step.set(row['step'])
        if self.profile=='AM lotnicze' and 'filter_hz' in row:
            if not self.custom_filter_selected():
                self.am_filter.set(f"{row['filter_hz']//1000} kHz");self.set_air_filter()
        elif 'filter_hz' in row:self.filter_adjustment=(row['mode'],row['filter_hz'])
        elif 'bandwidth' in row:self.filter_adjustment=None
        self.favorite=row if 'bandwidth' in row else None
        if self.thread and self.thread.is_alive():
            self.mode.set(row['mode'])
            if self.set_frequency(target):self.update_mode();return True
            self.favorite=previous
            self.reference=previous_reference
            self.filter_adjustment=previous_filter
            self.mode.set(previous_mode)
            return False
        if self.source.get().startswith('Malahit'):
            self.mode.set(row['mode']);self.start(target);return bool(self.thread and self.thread.is_alive())
        if not self.available():
            self.favorite=previous
            self.status.set('Zatrzymaj odbiór w pozostałych oknach przed użyciem RTL-SDR.')
            return False
        self.pending_reference=None;self.context=None;self.manual_dial=None
        self.mode.set(row['mode']);self.dial.set(str(target));self.update_mode()
        self.start(target)
        return self.favorite is None or bool(self.thread and self.thread.is_alive())
    def scan_favorites(self,group):
        if self.thread and self.thread.is_alive():
            self.status.set('Zatrzymaj bieżący odbiór przed uruchomieniem listy.')
            return False
        rows=[row for row in self.favorites.rows if row['group']==group]
        if not rows:
            self.status.set('Wybierz zapisaną listę częstotliwości.')
            return False
        self.start(channels=rows)
        if not self.thread or not self.thread.is_alive():return False
        self.last_list.set(group)
        return True

    def add_current_favorite(self):
        from tkinter import simpledialog,messagebox
        from hf_favorites import channel
        group=self.last_list.get() or 'Moja lista'
        frequency=self.frequency_mhz.get()
        mode,_,bandwidth=self.filter_spec()
        name=simpledialog.askstring('Dodaj częstotliwość',f'Nazwa pozycji {frequency} MHz na liście „{group}”',initialvalue=f'{frequency} MHz',parent=self.w)
        if name is None:return
        try:
            row=channel(group,name,frequency,mode,bandwidth)
            self.favorites.save([*self.favorites.rows,row])
        except (ValueError,OSError) as error:
            messagebox.showerror('Ulubione częstotliwości',str(error),parent=self.w)
            return
        self.redraw()
        if self.favorites_window and self.favorites_window.winfo_exists():
            self.favorites_window.event_generate('<<FavoritesChanged>>')
        self.status.set(f'Dodano {row["name"]} do listy „{group}”.')

    def show_favorites(self):
        if self.favorites_window and self.favorites_window.winfo_exists():
            self.favorites_window.lift()
            return
        from hf_favorites import channel
        from hf_modes import PASSBANDS,resolve
        window=self.favorites_window=tk.Toplevel(self.w)
        window.title('Ulubione częstotliwości')
        window.geometry('800x420')
        form=ttk.Frame(window,padding=8)
        form.pack(fill='x')
        frequency=float(self.dial.get())
        mode=resolve(self.mode.get(),frequency)[0]
        defaults=(self.last_list.get() or 'Moja lista','',f'{frequency/1e6:.6f}',mode,str(PASSBANDS[mode][1]-PASSBANDS[mode][0]))
        values=[tk.StringVar(window,value=value) for value in defaults]
        headings=('Lista','Nazwa','MHz','Tryb','Filtr (Hz)')
        for index,(heading,value) in enumerate(zip(headings,values)):
            ttk.Label(form,text=heading).grid(row=0,column=index,sticky='w',padx=4)
            if index==0:
                lists=entry=ttk.Combobox(form,textvariable=value,width=18)
            elif index==3:
                entry=ttk.Combobox(form,textvariable=value,values=tuple(PASSBANDS),state='readonly',width=8)
                def default_bandwidth(event):
                    low,high=PASSBANDS[values[3].get()]
                    values[4].set(str(high-low))
                entry.bind('<<ComboboxSelected>>',default_bandwidth)
            else:
                entry=ttk.Entry(form,textvariable=value,width=18 if index<2 else 12)
            entry.grid(row=1,column=index,sticky='ew',padx=4)
            form.columnconfigure(index,weight=1)
        table=ttk.Treeview(window,columns=headings,show='headings',selectmode='browse')
        for heading,width in zip(headings,(155,220,110,85,100)):
            table.heading(heading,text=heading)
            table.column(heading,width=width)
        table.pack(fill='both',expand=True,padx=8)
        message=tk.StringVar(window,value='Wybierz pozycję, aby dostroić odbiornik albo skanować całą jej listę.')
        ttk.Label(window,textvariable=message,wraplength=750).pack(fill='x',padx=8,pady=4)

        def refresh(event=None):
            lists['values']=sorted({row['group'] for row in self.favorites.rows},key=str.casefold)
            table.delete(*table.get_children())
            for index,row in enumerate(self.favorites.rows):
                table.insert('','end',iid=str(index),values=(row['group'],row['name'],f"{row['frequency']/1e6:.6f}",row['mode'],row['bandwidth']))

        def selected():
            selection=table.selection()
            return int(selection[0]) if selection else None

        def load_fields(event):
            index=selected()
            if index is not None:
                for variable,value in zip(values,table.item(str(index),'values')):
                    variable.set(value)

        def save(action):
            rows=list(self.favorites.rows)
            index=selected()
            try:
                if action=='add':
                    rows.append(channel(*(value.get() for value in values)))
                elif index is None:
                    message.set('Wybierz pozycję z tabeli.')
                    return
                elif action=='edit':
                    rows[index]=channel(*(value.get() for value in values))
                else:
                    rows.pop(index)
                self.favorites.save(rows)
            except (OSError,ValueError,OverflowError) as error:
                message.set(str(error))
                return
            refresh()
            self.redraw()
            message.set('Zapisano ulubione częstotliwości.')

        def tune_selected(event=None):
            index=selected()
            if index is not None and self.use_reference(self.favorites.rows[index]):
                window.destroy()

        def scan_selected():
            if self.scan_favorites(values[0].get().strip()):
                window.destroy()
            else:
                message.set(self.status.get())

        buttons=ttk.Frame(window,padding=8)
        buttons.pack(fill='x')
        for label,command in (('Dodaj',lambda:save('add')),('Zapisz zmiany',lambda:save('edit')),
                              ('Usuń',lambda:save('delete')),('Dostrój',tune_selected),('Skanuj listę',scan_selected)):
            ttk.Button(buttons,text=label,command=command).pack(side='left',padx=4)
        table.bind('<<TreeviewSelect>>',load_fields)
        table.bind('<Double-1>',tune_selected)
        window.bind('<<FavoritesChanged>>',refresh)
        refresh()
    def show_catalog(self):
        from hf_catalog import dialog,entries
        group='Aircraft' if self.profile=='AM lotnicze' else self.known_group.get()
        dialog(self.w,entries(group,*self.catalog_range),self.use_reference)

    def poll_spectrum(self):
        with self.lock:
            preview=self.preview;self.preview=None
            if preview is not None and self.scan_history and self.spectrum.wide:
                self.spectrum.panorama=self.scan_history.snapshot()
        if preview is None:return False
        # Minimised window or hidden spectrum: drop the frame instead of drawing it.
        if not self.spectrum.winfo_viewable():return False
        z,center=preview[:2];rate=preview[2] if len(preview)>2 else RATE
        self.spectrum.update_signal(z,rate,dict(frequency=center,offset=0,bw=rate*.8),paced=True)
        return True
    def show_rds(self,name='',radiotext=''):
        self.rds_name.set('Stacja RDS: '+(name or '—'))
        self.rds_text.set('RadioText: '+(radiotext or '—'))

    def poll(self):
        if self.closed:return
        if self.poll_timer is not None:self.w.after_cancel(self.poll_timer);self.poll_timer=None
        # One failing refresh must not stop the window's loop (buttons, status, audio level).
        try:self.poll_body()
        except Exception as error:
            if not getattr(self,'poll_error_reported',False):
                self.poll_error_reported=True
                try:self.w.report_callback_exception(type(error),error,error.__traceback__)
                except Exception:pass
        finally:
            if not self.closed:self.poll_timer=self.w.after(50,self.poll)
    def poll_body(self):
        if self.mesh_label and not self.mesh_running():self.mesh_finished(self.mesh_reason())
        changed=False
        for _ in range(128):
            try:kind,value=self.events.get_nowait()
            except queue.Empty:break
            if kind=='hit':changed=self.detections.feed(value) or changed
            elif kind in ('focus','channel_focus'):
                from hf_modes import resolve
                value,channel=value if kind=='channel_focus' else (value,None)
                if self.tune_target is not None and abs(value[1]-self.tune_target)>.5:continue
                self.scan_channel=channel
                self.context=value;center,focus,held=value
                if self.tune_target is not None:self.manual_dial=(center,focus,self.tune_target)
                if not self.manual_dial or self.manual_dial[:2]!=(center,focus):
                    self.manual_dial=None
                    dial=focus if channel else resolve(self.mode.get(),focus,peak=held)[1]
                    self.dial.set(str(round(dial)))
                self.update_mode()
                if held and self.tune_target is None and not channel:self.auto.schedule()
            elif kind=='auto_id':self.auto.result(*value)
            elif kind=='audio_error':self.audio_error='Błąd dźwięku: '+value+' · wybierz głośniki w Narzędziach i ponownie zaznacz Dźwięk.';self.audio_enabled.set(False);self.status.set('Audio niedostępne: '+value)
            elif kind=='audio_test':self.audio_status.set(value)
            elif kind=='rds':
                frequency,name,radiotext=value
                if frequency is None or round(frequency)==self.rds_channel:self.show_rds(name,radiotext)
            elif kind=='clip':self.clip_status.set(value)
            elif kind=='audio_rows':
                if self.spectrogram_on:self.spectrogram.feed(value)
            elif kind=='audio_level' and self.audio_enabled.get():
                level,name,squelch_open,channel_level=value
                squelch_status=''
                if squelch_open is not None:
                    state='otwarty' if squelch_open else 'wycisza'
                    squelch_status=f' · Squelch: {state} · kanał {channel_level:.0f} dBFS'
                self.audio_status.set(f'Dźwięk → {name[:65]} · poziom {level:.0f} dBFS'+squelch_status+(' · głośność 0%' if self.volume.get()==0 else ''))
            elif kind=='status':self.status.set(value)
            elif kind=='log':
                self.logs.append(value);self.logs=self.logs[-150:]
                if any(s in value.lower() for s in ('error','failed','chyba','błąd')):self.status.set(value.strip())
            elif kind=='done':
                self.show_rds()
                self.spectrogram.clear()
                if not self.status.get().startswith(('Błąd','Audio niedostępne')):self.status.set('Malahit I/Q zatrzymany. Wykrycia zachowane.' if self.source.get().startswith('Malahit') else 'Skan zatrzymany. Wykrycia zachowane.')
                if self.audio_enabled.get():self.audio_status.set('Dźwięk: odbiór zatrzymany · uruchom odbiór lub Test dźwięku.')
        if changed:self.dirty=True;self.fill_table();self.draw_overview()
        if self.dirty and time.monotonic()-self.last_save>1:self.save()
        self.sync_spectrum_view()
        running=bool(self.thread and self.thread.is_alive())
        if not running and self.pending_reference:
            row=self.pending_reference;self.pending_reference=None
            self.use_reference(row);running=bool(self.thread and self.thread.is_alive())
        mesh=bool(self.mesh_label)
        self.receiver_state.set(f'● {self.mesh_label} · dekodowanie' if mesh and not running else ('● Odbiór · ' if running else '● Gotowy · ')+self.source.get())
        manual=self.source.get().startswith('Malahit')
        self.bias_check.state(['disabled'] if running or manual else ['!disabled'])
        self.bias_toolbar.state(['disabled'] if running or manual else ['!disabled'])
        self.next_button.configure(text='Wznów skan' if self.tune_target is not None else 'Dalej')
        self.source_picker.configure(state='disabled' if running else 'readonly')
        self.input_picker.configure(state='disabled' if running else 'readonly');self.rate_picker.configure(state='disabled' if running else 'readonly');self.center_entry.configure(state='disabled' if running else 'normal')
        mesh=mesh or self.dab_active()   # DAB+ also holds the tuner: Start lit, Stop active
        self.stop_button.state(['!disabled'] if running or mesh else ['disabled'])
        for b in (self.next_button,self.hold_button):b.state(['!disabled'] if running and not manual else ['disabled'])
        self.start_button.state(['disabled'] if running or mesh else ['!disabled'])
        self.full_view.buttons['Start odbioru'].state(['disabled'] if running else ['!disabled'])
        self.full_view.buttons['Stop odbioru'].state(['!disabled'] if running and not self.stop.is_set() else ['disabled'])
        self.full_view.buttons['Wznów skan'].state(['!disabled'] if running and not manual else ['disabled'])
        self.full_view.buttons['Zatrzymaj skan'].state(['!disabled'] if running and not manual else ['disabled'])
        self.clip_check.state(['disabled'] if running or manual else ['!disabled'])
        has_last=any(row['group']==self.last_list.get() for row in self.favorites.rows)
        self.last_list_button.state(['!disabled'] if has_last and not running and not manual else ['disabled'])
        self.test_button.state(['disabled'] if self.test_thread and self.test_thread.is_alive() else ['!disabled'])
        self.band_picker.configure(state='disabled' if running or manual else 'readonly');self.hold_check.state(['disabled'] if running or manual else ['!disabled'])
        for key,e in self.entry_keys.items():e.configure(state='disabled' if running or (manual and key!='threshold') else 'normal')
        for child in self.malahit_controls.winfo_children():
            if isinstance(child,(ttk.Button,ttk.Checkbutton)):child.state(['disabled'] if running else ['!disabled'])
        tiles_off=manual or (running and not self.profile)
        for button in self.band_tiles.buttons.values():button.state(['disabled'] if tiles_off else ['!disabled'])
    def close(self):
        if self.closed:return
        self.pending_reference=None;self.stop.set();self.test_stop.set()
        while True:
            try:kind,value=self.events.get_nowait()
            except queue.Empty:break
            if kind=='hit':self.dirty=self.detections.feed(value) or self.dirty
        self.save();self.layout.capture();self.preferences.save({'panes':self.layout.ratios});self.closed=True
        for timer in (self.poll_timer,self.layout_timer):
            if timer is not None:self.w.after_cancel(timer)
        from receiver_layout import cancel_callbacks
        cancel_callbacks(self.w);self.w.destroy()
