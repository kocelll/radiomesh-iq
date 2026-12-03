"""Independent CW receiver window; worker never reads Tk variables."""
from pathlib import Path
import os,queue,subprocess,sys,threading,time,wave,json
import numpy as np
from cw import Decoder
from level_meter import LevelMeter
from spectrum_controls import PREVIEW_INPUT_HZ,PREVIEW_MAX_HZ

from view_layout import fit_window,wrap_toolbar


class Window:
    def __init__(self,parent,output):
        import tkinter as tk
        from tkinter import ttk
        self.output=Path(output);self.closed=False;self.stop=threading.Event();self.thread=None;self.events=queue.Queue(maxsize=1000)
        self.w=tk.Toplevel(parent);self.w.title('RadioMesh IQ — CW / RTTY / FT8 / FT4 / JS8 / WSPR / PSK31 / Olivia / MFSK16');fit_window(self.w,1080,900,980,680)
        from receiver_health import Monitor,popup
        self.health=Monitor();self.health_text=tk.StringVar(value=self.health.summary())
        from click_tuning import Retune
        self.live_input=False
        self.retuner=Retune(self.w,lambda:self.thread if self.live_input else None,self.stop,self.start,lambda s:self.status.set(s))
        f=ttk.Frame(self.w,padding=12);f.pack(fill='both',expand=True)
        self.view='normal'
        title=ttk.Frame(f);title.pack(fill='x')
        ttk.Label(title,text='Dekodery audio / I/Q',style='Title.TLabel').pack(side='left')
        from ui_theme import selector as theme_selector
        theme_selector(title)
        self.tools=ttk.LabelFrame(f,text='Narzędzia',padding=6)
        self.tool_actions=ttk.Frame(self.tools);self.tool_actions.pack(fill='x')
        self.file_tools=ttk.Frame(self.tools);self.file_tools.pack(fill='x',pady=4)
        toolbar=ttk.Frame(f);toolbar.pack(fill='x',pady=(0,4))
        ttk.Button(self.tool_actions,text='Stan odbiornika',command=lambda:popup(self.w,self.health_text)).pack(side='left',padx=3)
        self.restore_button=ttk.Button(title,text='Przywróć widok · Esc',command=lambda:self.set_view('normal'))
        ttk.Button(title,text='Pełne widmo · F11',command=lambda:self.set_view('spectrum')).pack(side='left',padx=3)
        ttk.Button(title,text='Pełne wyniki',command=lambda:self.set_view('results')).pack(side='left',padx=3)
        ttk.Button(toolbar,text='Start',command=self.start,style='Start.TButton').pack(side='left',padx=3)
        ttk.Button(toolbar,text='Stop',command=self.retuner.cancel).pack(side='left',padx=3)
        self.controls=ttk.LabelFrame(f,text='Odbiornik i emisja',padding=6);self.controls.pack(fill='x')
        header=ttk.Frame(self.controls);header.pack(fill='x')
        self.mode=tk.StringVar(value='CW / Morse')
        self.clock_summary=tk.StringVar()
        self.clock_sync_status='czas systemowy, synchronizacja niezweryfikowana'
        self.clock_feedback=''
        self.clock_syncing=False
        self.clock_buttons=[]
        clockbar=ttk.Frame(toolbar);clockbar.pack(side='left')
        self.add_clock_controls(clockbar)
        self.mode_picker=ttk.Combobox(toolbar,textvariable=self.mode,values=['CW / Morse','RTTY','FT8','FT4','JS8','WSPR','PSK31','Olivia','MFSK16'],state='readonly',width=12)
        self.mode_picker.pack(side='left',padx=4)
        self.mode_picker.bind('<<ComboboxSelected>>',self.mode_changed)
        ttk.Button(toolbar,text='Stacje / częstotliwości',command=self.show_catalog).pack(side='left',padx=4)
        from digital_presets import BANDS
        self.band=tk.StringVar(value='40 m')
        ttk.Label(header,text='Preset pasma').pack(side='left')
        band=ttk.Combobox(header,textvariable=self.band,values=list(BANDS),state='readonly',width=8);band.pack(side='left',padx=5);band.bind('<<ComboboxSelected>>',lambda e:self.apply_band())
        self.band_picker=band
        ttk.Button(header,text='Zastosuj pasmo',command=self.apply_band).pack(side='left')
        row=ttk.Frame(self.controls);row.pack(fill='x',pady=4)
        self.source=tk.StringVar(value='Audio / Malahit RX')
        ttk.Combobox(row,textvariable=self.source,values=['Audio / Malahit RX','Malahit / stereo I/Q','RTL-SDR V4 USB','SDRplay USB'],state='readonly',width=25).pack(side='left')
        self.device=ttk.Combobox(row,state='readonly',width=24);self.device.pack(side='left',padx=8,fill='x',expand=True)
        ttk.Button(row,text='Odśwież wejścia',command=self.refresh).pack(side='left')
        from sdrplay_controls import Controls
        self.rsp=Controls(self.controls,self.source)
        self.vars={};row=ttk.Frame(self.controls);row.pack(fill='x')
        for col,(key,label,value) in enumerate([('rate','Audio / Malahit I/Q Hz','48000'),('tone','Ton audio Hz','700'),('offset','Ton w I/Q Hz','700'),('wpm','Tempo WPM','20')]):
            cell=ttk.Frame(row);cell.grid(row=0,column=col,sticky='ew',padx=4);row.columnconfigure(col,weight=1)
            ttk.Label(cell,text=label).pack(anchor='w');v=tk.StringVar(value=value);self.vars[key]=v;ttk.Entry(cell,textvariable=v,width=12).pack(fill='x')
        row=ttk.Frame(self.controls);row.pack(fill='x',pady=3)
        self.auto=tk.BooleanVar(value=True);ttk.Checkbutton(row,text='Automatyczne tempo',variable=self.auto).pack(side='left')
        self.save=tk.BooleanVar(value=False);ttk.Checkbutton(self.file_tools,text='Zapis odczytanego tekstu',variable=self.save).pack(side='left',padx=12)
        row=ttk.LabelFrame(self.controls,text='RTTY — 5-bit ITA2',padding=3);row.pack(fill='x',pady=4)
        self.rtty_controls=row
        for key,label,value in [('mark','Mark Hz','2125'),('shift','Shift Hz','170'),('baud','Baud','45.45')]:
            ttk.Label(row,text=label).pack(side='left',padx=3);v=tk.StringVar(value=value);self.vars[key]=v;ttk.Entry(row,textvariable=v,width=8).pack(side='left')
        self.reverse=tk.BooleanVar(value=False);ttk.Checkbutton(row,text='Odwróć mark / space',variable=self.reverse).pack(side='left',padx=10)
        from olivia import DEFAULT_FORMAT, FORMATS
        self.olivia_mode=tk.StringVar(value=DEFAULT_FORMAT)
        self.olivia_controls=ttk.LabelFrame(self.controls,text='Olivia MFSK',padding=3)
        ttk.Label(self.olivia_controls,text='Format (tony / Hz)').pack(side='left',padx=3)
        self.olivia_picker=ttk.Combobox(self.olivia_controls,textvariable=self.olivia_mode,values=FORMATS,state='readonly',width=10)
        self.olivia_picker.pack(side='left')
        radio=ttk.LabelFrame(self.controls,text='RF i ustawienia RTL V4',padding=5);radio.pack(fill='x')
        self.radio_controls=radio
        self.ft8_rtl_gain=tk.StringVar(value='38.6')
        self.ft8_rtl_rate=tk.StringVar(value='240000')
        self.ft4_rtl_gain=tk.StringVar(value='38.6')
        self.ft4_rtl_rate=tk.StringVar(value='240000')
        for col,(key,label,value) in enumerate([('frequency','RF Hz','7030000'),('index','Indeks USB','0'),('gain','Gain dB (0 AUTO)','5'),('ppm','PPM','0')]):
            ttk.Label(radio,text=label).grid(row=0,column=col*2,padx=3)
            v=tk.StringVar(value=value);self.vars[key]=v
            entry=ttk.Entry(radio,textvariable=v,width=12 if key=='frequency' else 6)
            entry.grid(row=0,column=col*2+1,padx=3)
            if key=='gain':self.gain_entry=entry
        self.note=tk.StringVar(value='')
        self.biastee=tk.BooleanVar(value=False)
        ttk.Checkbutton(radio,text='Bias-Tee — zasilanie anteny RTL (przy Start)',variable=self.biastee).grid(row=1,column=0,columnspan=8,sticky='w')
        ttk.Label(self.tools,textvariable=self.note,wraplength=900).pack(fill='x',pady=4)
        for label,fn in [('Otwórz WAV',self.open_file),('Wyczyść tekst',self.clear),('Zapisz tekst…',self.export)]:ttk.Button(self.file_tools,text=label,command=fn).pack(side='left',padx=3)
        self.status=tk.StringVar(value='Gotowy. Dekodery eksperymentalne; szum i nakładające się sygnały mogą powodować błędy.')
        self.status_label=ttk.Label(f,textvariable=self.status,wraplength=950);self.status_label.pack(anchor='w',pady=2)
        clockrow=ttk.Frame(self.tools);clockrow.pack(fill='x')
        self.clock=tk.StringVar()
        ttk.Label(clockrow,textvariable=self.clock,wraplength=650).pack(side='left',fill='x',expand=True)
        ttk.Button(clockrow,text='Ustawienia zegara',command=self.clock_settings).pack(side='right')
        split=ttk.Panedwindow(f,orient='vertical');split.pack(fill='both',expand=True);self.split=split
        from digital_spectrum import Spectrum
        self.spectrum=Spectrum(split,monitor=self.health);split.add(self.spectrum,weight=2)
        self.spectrum.on_tune=self.tune
        pane=ttk.Frame(split);split.add(pane,weight=1);self.results=pane
        split.bind('<Configure>',lambda e:self.layout_panes())
        self.w.bind('<Escape>',lambda e:self.set_view('normal'))
        self.w.bind('<F11>',lambda e:self.set_view('normal' if self.view!='normal' else 'spectrum'))
        self.preview_lock=threading.Lock();self.preview=None
        self.sample_count=0;self.sample_at=0;self.decoded_chars=0
        self.reception=tk.StringVar(value='Próbki: oczekiwanie · odczyt: 0 znaków')
        ttk.Label(f,textvariable=self.reception,style='MainMuted.TLabel').pack(fill='x',before=self.split)
        readout_header=ttk.Frame(pane)
        readout_header.pack(fill='x',pady=(2,4))
        ttk.Label(readout_header,text='Odczyt',style='Title.TLabel').pack(side='left')
        LevelMeter(readout_header,self.health).pack(side='right',padx=8)
        self.text=tk.Text(pane,wrap='word',font=('Consolas',10),height=4,relief='flat',highlightthickness=0,padx=10,pady=6)
        scroll=ttk.Scrollbar(pane,command=self.text.yview);self.text.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');self.text.pack(fill='both',expand=True)
        self.text.configure(state='disabled');self.ids=[];self.refresh();self.w.protocol('WM_DELETE_WINDOW',self.close);self.w.after(100,self.poll)
        self.listen=tk.BooleanVar(value=True);self.volume=tk.DoubleVar(value=35);self.listen_lock=threading.Lock()
        self.listen_snapshot=(True,.35,None);self.pending_offset=None;self.pending_tone=None;self.output_devices={};self.output_name=tk.StringVar(value='Domyślne głośniki')
        self.audio_status=tk.StringVar(value='Dźwięk: włączony · 35%');self.listening=tk.StringVar(value='Nasłuch: wyłączony')
        audio_bar=ttk.Frame(self.spectrum);audio_bar.pack(fill='x',before=self.spectrum.controls)
        ttk.Checkbutton(audio_bar,text='Dźwięk',variable=self.listen).pack(side='left')
        ttk.Label(audio_bar,text='Głośność').pack(side='left',padx=4)
        ttk.Scale(audio_bar,from_=0,to=100,variable=self.volume,length=100).pack(side='left')
        ttk.Label(self.tools,textvariable=self.audio_status,wraplength=350).pack(fill='x',pady=3)
        out=ttk.LabelFrame(self.controls,text='Wyjście odsłuchu',padding=4);out.pack(fill='x')
        self.output_picker=ttk.Combobox(out,textvariable=self.output_name,state='readonly',width=25);self.output_picker.pack(fill='x')
        ttk.Button(out,text='Odśwież wyjścia dźwięku',command=self.refresh_outputs).pack(fill='x')
        self.audio_test_stop=threading.Event();self.audio_test_thread=None
        ttk.Button(out,text='Test dźwięku',command=self.test_audio).pack(fill='x')
        for variable in (self.listen,self.volume,self.output_name):variable.trace_add('write',self.audio_settings)
        self.refresh_outputs();self.audio_settings()
        self.capture_rate=tk.StringVar(value='1000000');self.wide_preview=tk.BooleanVar(value=True);self.preview_wide=True
        self.preview_centered=False
        self.swap=tk.BooleanVar(value=False)
        rates=ttk.Frame(self.controls);rates.pack(fill='x')
        ttk.Label(rates,text='Próbkowanie RTL / SDRplay Hz').pack(anchor='w')
        self.capture_rate_picker=ttk.Combobox(rates,textvariable=self.capture_rate,values=['1000000','240000','960000'],state='readonly')
        self.capture_rate_picker.pack(fill='x')
        ttk.Checkbutton(rates,text='Odwróć widmo I/Q',variable=self.swap).pack(anchor='w')
        def preview_changed(*args):
            with self.listen_lock:self.preview_wide=self.wide_preview.get()
            self.update_rf_scale()
        self.wide_preview.trace_add('write',preview_changed)
        ttk.Label(audio_bar,text='Podgląd widma:').pack(side='left',padx=(8,2))
        self.preview_range=tk.StringVar(value='Całe wejście')
        ttk.Combobox(audio_bar,textvariable=self.preview_range,values=('2 kHz','Pasmo audio','Całe wejście'),
                     state='readonly',width=12).pack(side='left')
        ttk.Label(audio_bar,textvariable=self.audio_status,style='MainMuted.TLabel').pack(side='left',padx=8)
        def range_changed(*args):
            choice=self.preview_range.get()
            self.spectrum.maximum_span=2000 if choice in ('Wąskie','2 kHz') else None
            with self.listen_lock:self.preview_centered=choice!='Całe wejście'
            self.wide_preview.set(choice=='Całe wejście')
            self.spectrum.controls.full_view()
        self.preview_range.trace_add('write',range_changed)
        self.source.trace_add('write',preview_changed);preview_changed()
        self.running_mode='CW / Morse'
        self.applied_band=self.band.get()
        self.source.trace_add('write',lambda *a:self.update_hint())
        for key in ('frequency','tone','rate','mark','shift'):self.vars[key].trace_add('write',lambda *a:self.update_hint())
        usb_rates=(self.capture_rate,self.ft8_rtl_rate,self.ft4_rtl_rate)
        for variable in usb_rates:variable.trace_add('write',lambda *a:self.update_hint())
        for variable in (self.mode,self.source):variable.trace_add('write',self.update_usb_controls)
        self.update_hint()
        self.show_mode_controls();self.tick_clock()
        from preferences import Preferences,PaneLayout
        self.layout=PaneLayout(self.split,'Wysokość odczytu')
        self.spectrum.controls.on_options_changed=lambda:self.w.after_idle(self.layout_panes)
        decoder_settings=dict(ft8_rtl_rate=self.ft8_rtl_rate,ft8_rtl_gain=self.ft8_rtl_gain,
                              ft4_rtl_rate=self.ft4_rtl_rate,ft4_rtl_gain=self.ft4_rtl_gain)
        self.preferences=Preferences('digital',self.w,dict(self.vars,**self.rsp.vars,**decoder_settings,**{'waterfall_'+k:v for k,v in self.spectrum.controls.variables.items()},mode=self.mode,source=self.source,band=self.band,auto=self.auto,reverse=self.reverse,listen=self.listen,volume=self.volume,capture_rate=self.capture_rate,wide_preview=self.wide_preview,preview_range=self.preview_range,swap=self.swap,olivia_mode=self.olivia_mode),{'device':self.device,'output':self.output_picker})
        extra=self.preferences.restore();self.layout.ratios=extra.get('panes',{})
        if 'preview_range' not in self.preferences.saved.get('values',{}) and not self.wide_preview.get():
            self.preview_range.set('Pasmo audio')
        legacy_preview={'Wąskie':'2 kHz','Normalne':'Pasmo audio'}
        if self.preview_range.get() in legacy_preview:self.preview_range.set(legacy_preview[self.preview_range.get()])
        if self.source.get()=='Stereo I/Q':self.source.set('Malahit / stereo I/Q')
        from user_profiles import Profiles
        self.profiles=Profiles(self.preferences,lambda:bool((self.thread and self.thread.is_alive()) or self.retuner.timer is not None),self.profile_changed)
        from receiver_defaults import Defaults
        self.defaults=Defaults(self.controls,self.preferences,self.profiles.busy,lambda:(self.biastee.set(False),self.profile_changed()),self.spectrum,self.status)
        ttk.Button(self.tool_actions,text='Moje profile',command=self.profiles.open).pack(side='left',padx=3)
        self.applied_band=self.band.get();self.show_mode_controls();self.update_hint()
        from receiver_layout import Panels
        self.panels=Panels(toolbar,self.controls,self.tools,self.status_label,lambda:self.set_view('normal'),receiver_open=False)
        wrap_toolbar(toolbar)
        from module_layout import Dock
        self.dock=Dock(f,[title,toolbar],self.controls,[self.tools])
        from view_layout import FullView
        self.full_view=FullView(f,self.split,[('Start odbioru',self.start),('Stop odbioru',self.retuner.cancel),
                                            ('Wyjdź · Esc',lambda:self.set_view('normal'))],
                                window=self.w,restore=lambda:self.set_view('normal'))
        self.full_view.add_readout(self.listening)
        self.add_clock_controls(self.full_view.bar)
        self.spectrum.controls.poll_preview(self.poll_spectrum,lambda:bool(
            (self.preview is not None or (self.thread and self.thread.is_alive()))
            and self.spectrum.winfo_ismapped() and not self.full_view.plot_paused))
        from frequency_controls import Bar,MODE_STEPS
        auto_step=lambda hz:MODE_STEPS.get(self.mode.get(),'100 Hz')
        tuning_vars=[self.vars['frequency'],self.vars['offset'],self.source,self.mode]
        self.frequency_bar=Bar(self.spectrum,self.rf_frequency,self.set_rf_frequency,self.status.set,tuning_vars,prominent=True,auto_step=auto_step)
        self.frequency_bar.pack(fill='x',before=audio_bar);self.frequency_bar.attach(self.spectrum)
        self.result_tuning=Bar(self.results,self.rf_frequency,self.set_rf_frequency,self.status.set,tuning_vars,step=self.frequency_bar.step,prominent=True,auto_step=auto_step)
        for variable in (self.vars['frequency'],self.vars['offset'],self.source,self.mode,*usb_rates):variable.trace_add('write',lambda *a:self.update_rf_scale())
        ttk.Label(self.frequency_bar,textvariable=self.listening,style='MainMuted.TLabel').pack(anchor='w')
        ttk.Label(self.result_tuning,textvariable=self.listening,style='MainMuted.TLabel').pack(anchor='w')
        result_audio=ttk.Frame(self.result_tuning);result_audio.pack(fill='x')
        ttk.Checkbutton(result_audio,text='Dźwięk',variable=self.listen).pack(side='left')
        ttk.Scale(result_audio,from_=0,to=100,variable=self.volume,length=100).pack(side='left')
        self.update_rf_scale()
        self.w.after_idle(self.layout_panes)
    def audio_settings(self,*args):
        with self.listen_lock:self.listen_snapshot=(self.listen.get(),self.volume.get()/100,self.output_devices.get(self.output_name.get()))
        if not self.listen.get() or self.volume.get()<=0:self.audio_status.set('Dźwięk: wyciszony')
    def refresh_outputs(self):
        from hf_audio import outputs
        try:self.output_devices={name:index for index,name in outputs()}
        except Exception:self.output_devices={}
        self.output_picker.configure(values=['Domyślne głośniki',*self.output_devices])
        if self.output_name.get() not in self.output_devices:self.output_name.set('Domyślne głośniki')
        self.audio_settings()
    def test_audio(self):
        if self.audio_test_thread and self.audio_test_thread.is_alive():return
        from hf_audio import test_tone
        self.audio_test_stop.clear();device=self.output_devices.get(self.output_name.get());volume=max(.1,self.volume.get()/100)
        def worker():
            try:test_tone(device,volume,self.audio_test_stop)
            except Exception as error:self.emit('audio','Błąd testu dźwięku: '+str(error))
        self.audio_test_thread=threading.Thread(target=worker,daemon=True);self.audio_test_thread.start()
    def rf_frequency(self):
        return float(self.vars['frequency'].get())+(float(self.vars['offset'].get()) if self.source.get()!='Audio / Malahit RX' else 0)
    def usb_parameters(self):
        if self.source.get()=='RTL-SDR V4 USB':
            mode=self.mode.get()
            if mode=='FT8':return self.ft8_rtl_rate,self.ft8_rtl_gain
            if mode=='FT4':return self.ft4_rtl_rate,self.ft4_rtl_gain
        return self.capture_rate,self.vars['gain']
    def update_usb_controls(self,*_):
        rate,gain=self.usb_parameters()
        self.capture_rate_picker.configure(textvariable=rate)
        self.gain_entry.configure(textvariable=gain)
        self.update_hint()
    def update_rf_scale(self):
        if self.spectrum.latest is None:
            try:
                iq=self.source.get()!='Audio / Malahit RX'
                wide=iq and self.wide_preview.get()
                self.spectrum.rf_center=float(self.vars['frequency'].get()) if wide else (self.rf_frequency() if iq else None)
                self.spectrum.planned_rate=int(self.usb_parameters()[0].get()) if wide and self.source.get().startswith(('RTL','SDRplay')) else (int(self.vars['rate'].get()) if wide else 8000)
            except ValueError:return
            self.spectrum.draw()
    def set_rf_frequency(self,hz):
        from frequency_controls import band_for
        from digital_presets import bands_for_mode
        bands=bands_for_mode(self.mode.get())
        source=self.source.get();center=float(self.vars['frequency'].get());offset=float(self.vars['offset'].get())
        minimum=500000 if source.startswith('RTL') else 1000
        maximum=1766000000 if source.startswith('RTL') else 2000000000
        if not minimum<=hz-offset<=maximum:raise ValueError('Częstotliwość poza zakresem wybranego odbiornika.')
        if source.startswith('Malahit'):
            if abs(hz-center)>=float(self.vars['rate'].get())*.45:
                raise ValueError('Poza dostępnym I/Q. Przestrój Malahita ręcznie i wpisz RF środka w Odbiornik.')
            self.vars['offset'].set(str(round(hz-center)))
        elif source=='Audio / Malahit RX':
            self.vars['frequency'].set(str(round(hz)))
            band=band_for(hz)
            if band in bands:self.band.set(band);self.applied_band=band
            self.status.set('Audio RX: częstotliwość odniesienia ustawiona; radio Malahit przestrój ręcznie.')
            return True
        else:
            rate=int(self.usb_parameters()[0].get())
            if abs(hz-center)<rate*.4:self.vars['offset'].set(str(round(hz-center)))
            else:self.vars['frequency'].set(str(round(hz)));self.vars['offset'].set('0')
        band=band_for(hz)
        if band in bands:self.band.set(band);self.applied_band=band
        self.listening.set(f'Żądane: {hz/1e6:.6f} MHz · przestrajanie' if self.thread and self.thread.is_alive() else f'Ustawiono: {hz/1e6:.6f} MHz')
        self.update_rf_scale()
        if not self.queue_live_offset():self.retuner.apply(f'RF {hz/1e6:.6f} MHz')
        return True
    def queue_live_offset(self):
        active=getattr(self,'active_config',{})
        offset=float(self.vars['offset'].get())
        if not (self.live_input and self.thread and self.thread.is_alive() and not self.stop.is_set()
                and active.get('source')==self.source.get() and active.get('mode')==self.mode.get()
                and active.get('frequency')==float(self.vars['frequency'].get())
                and abs(offset)<active['rate']*.45):
            return False
        with self.listen_lock:self.pending_offset=offset
        return True
    def profile_changed(self):
        if self.source.get()=='Stereo I/Q':self.source.set('Malahit / stereo I/Q')
        self.applied_band=self.band.get();self.show_mode_controls();self.update_hint()
    def layout_panes(self):
        if self.closed or not hasattr(self,'layout'):return
        self.layout.show_controls()
        if len(self.split.panes())!=2:return
        controls=self.spectrum.controls
        mode=self.view+'-options' if controls.panel.winfo_manager() else self.view
        minimum=controls.minimum_plot_pane_height(self.split)
        self.layout.apply(mode,[.82 if self.view=='spectrum' else .62],minimums=(minimum,),
                          required_minimums=(controls.minimum_plot_pane_height(self.split,100),))
    def set_view(self,view):
        if view==self.view:return
        if view=='normal':self.full_view.set(False)
        self.layout.capture()
        self.view=view
        self.result_tuning.pack_forget()
        if view=='results':self.result_tuning.pack(side='top',fill='x',before=self.text)
        for child in list(self.split.panes()):self.split.forget(child)
        if view=='normal':
            self.panels.set_full(False)
            self.split.add(self.spectrum,weight=2);self.split.add(self.results,weight=1)
            self.restore_button.pack_forget()
        else:
            self.panels.set_full(True)
            if view=='spectrum':self.split.add(self.spectrum,weight=4)
            self.split.add(self.results,weight=1)
            self.restore_button.pack(side='right')
        if view!='normal':self.full_view.set(True)
        self.w.attributes('-fullscreen',view!='normal')
        self.w.after_idle(self.layout_panes)
    def show_mode_controls(self):
        from digital_presets import bands_for_mode
        self.band_picker['values']=list(bands_for_mode(self.mode.get()))
        if self.mode.get()=='RTTY':self.rtty_controls.pack(fill='x',pady=2,before=self.radio_controls)
        else:self.rtty_controls.pack_forget()
        if self.mode.get()=='Olivia':self.olivia_controls.pack(fill='x',pady=2,before=self.radio_controls)
        else:self.olivia_controls.pack_forget()
    def tune(self,hz,marker=None):
        from click_tuning import digital_values
        iq=self.source.get()!='Audio / Malahit RX'
        if iq and self.spectrum.rf_center is not None:hz+=self.spectrum.rf_center-float(self.vars['frequency'].get())
        changes=digital_values(self.mode.get(),iq,hz,marker,dict({k:v.get() for k,v in self.vars.items()},olivia_mode=self.olivia_mode.get()))
        if not changes:
            if self.mode.get() in ('Olivia','MFSK16'):
                self.status.set(f'{self.mode.get()}: wybierz środek sygnału tak, aby cały kanał mieścił się w paśmie audio.');return
            if self.mode.get()=='PSK31':
                self.status.set('PSK31: wybierz ton 150–3300 Hz.');return
            mode=self.mode.get()
            if mode=='WSPR':
                self.status.set('WSPR audio: ustaw radio w USB tak, aby sygnały były w okolicy 1500 Hz.');return
            self.status.set(f'{mode} audio: odbiór całego pasma 0–3 kHz; częstotliwość ustaw na radiu.' if mode in ('FT8','FT4','JS8') else 'RTTY: zachowaj odstęp mark/space 10–1000 Hz.');return
        for key,value in changes.items():self.vars[key].set(str(value))
        if self.mode.get() in ('PSK31','Olivia','MFSK16') and 'tone' in changes and self.live_input and self.thread and self.thread.is_alive():
            with self.listen_lock:self.pending_tone=changes['tone']
            return
        if changes.keys()!={'offset'} or not self.queue_live_offset():
            self.retuner.apply('Strojenie: '+', '.join(f'{k} {v:g} Hz' for k,v in changes.items()))
    def add_clock_controls(self, parent):
        from tkinter import ttk
        ttk.Label(parent,textvariable=self.clock_summary,style='MainMuted.TLabel').pack(side='left',padx=5)
        label='Synchronizuj zegar' if sys.platform=='win32' else 'Ustawienia zegara'
        self.clock_buttons.append(ttk.Button(parent,text=label,command=self.sync_clock))
        self.refresh_clock_buttons()

    def refresh_clock_buttons(self):
        from ft8_mode import SLOT_SECONDS
        timed=self.mode.get() in SLOT_SECONDS
        busy=self.clock_syncing or bool(self.thread and self.thread.is_alive()) or self.retuner.timer is not None
        for button in self.clock_buttons:
            if timed and not button.winfo_manager():button.pack(side='left',padx=3)
            elif not timed and button.winfo_manager():button.pack_forget()
            button.state(['disabled'] if busy else ['!disabled'])

    def tick_clock(self):
        if self.closed:return
        from datetime import datetime,timezone
        from ft8_mode import SLOT_SECONDS
        now=time.time();utc=datetime.fromtimestamp(now,timezone.utc).strftime('%H:%M:%S')
        mode=self.mode.get();period=SLOT_SECONDS.get(mode)
        countdown=f'{mode} za {period-now%period:.1f} s' if period else ''
        self.clock_summary.set(' · '.join(part for part in (f'UTC {utc}',countdown,
                                                          self.clock_feedback if period else '') if part))
        self.clock.set(f'UTC {utc} · '+(f'następny okres {countdown} · ' if countdown else '')+self.clock_sync_status)
        self.w.after(250,self.tick_clock)

    def sync_clock(self):
        if self.clock_syncing or (self.thread and self.thread.is_alive()) or self.retuner.timer is not None:
            return
        if sys.platform!='win32':
            self.clock_settings()
            return
        self.clock_syncing=True
        self.clock_sync_status='synchronizacja w toku'
        self.clock_feedback='synchronizacja…'
        self.status.set('Synchronizacja zegara… Potwierdź monit Windows, jeśli się pojawi.')
        self.refresh_clock_buttons()

        def synchronize():
            try:
                powershell=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
                command=("$ErrorActionPreference='Stop'; "
                         r"$tool=Join-Path $env:SystemRoot 'System32\w32tm.exe'; "
                         "$process=Start-Process -FilePath $tool -ArgumentList '/resync' "
                         "-Verb RunAs -WindowStyle Hidden -Wait -PassThru; exit $process.ExitCode")
                result=subprocess.run([str(powershell),'-NoProfile','-NonInteractive','-Command',command],
                                      creationflags=subprocess.CREATE_NO_WINDOW,check=False)
                success=result.returncode==0
            except OSError:
                success=False
            self.clock_result.put(success)

        self.clock_result=queue.SimpleQueue()
        threading.Thread(target=synchronize,daemon=True).start()

    def finish_clock_sync(self):
        try:success=self.clock_result.get_nowait()
        except queue.Empty:return
        self.clock_syncing=False
        self.clock_sync_status=('Windows potwierdził synchronizację' if success
                                else 'synchronizacja nie została potwierdzona')
        self.clock_feedback='zsynchronizowano' if success else 'sprawdź ustawienia czasu'
        self.status.set(self.clock_sync_status+'.' if success else
                        'Windows nie zsynchronizował zegara. Użyj „Synchronizuj teraz” w ustawieniach daty i godziny.')
        if not success:self.clock_settings()

    def clock_settings(self):
        from tkinter import messagebox
        if sys.platform=='win32':
            try:os.startfile('ms-settings:dateandtime')
            except OSError:messagebox.showinfo('Zegar dekodera','Otwórz ustawienia daty i godziny w Windows i wybierz „Synchronizuj teraz”.',parent=self.w)
        else:messagebox.showinfo('Zegar dekodera','Włącz automatyczną synchronizację czasu przez internet. FT8, FT4, JS8 i WSPR korzystają z zegara systemowego UTC.',parent=self.w)
    def update_hint(self):
        from digital_presets import hint
        try:self.note.set(hint(self.source.get(),self.mode.get(),float(self.vars['frequency'].get()),float(self.vars['tone'].get()),float(self.usb_parameters()[0].get()) if self.source.get().startswith(('RTL','SDRplay')) else float(self.vars['rate'].get()),float(self.vars['mark'].get()),float(self.vars['shift'].get())))
        except ValueError:self.note.set('Uzupełnij RF Hz, ton i próbkowanie; Malahit trzeba przestrajać ręcznie.')
    def apply_band(self):
        from tkinter import messagebox
        if self.thread and self.thread.is_alive():
            self.band.set(self.applied_band);messagebox.showinfo('Pasmo','Najpierw zatrzymaj odbiór przed zmianą pasma.',parent=self.w);return
        from digital_presets import preset,bands_for_mode
        bands=bands_for_mode(self.mode.get())
        if self.band.get() not in bands:
            self.status.set('Częstotliwość własna — ustaw MHz nad widmem.');return
        for k,v in preset(self.band.get(),self.mode.get()).items():self.vars[k].set(str(v))
        self.reverse.set(False);self.applied_band=self.band.get();self.spectrum.clear();self.update_hint()
    def mode_changed(self,event=None):
        if self.thread and self.thread.is_alive():self.mode.set(self.running_mode);return
        from digital_presets import bands_for_mode
        if self.mode.get() in ('Olivia','MFSK16') and self.band.get() not in bands_for_mode(self.mode.get()):
            self.band.set('40 m')
        self.clear();self.show_mode_controls()
        self.status.set('Gotowy: '+self.mode.get()+'. Poprzednie wyniki wyczyszczone; uruchom odbiór.')
        self.apply_band()
    def show_catalog(self):
        from hf_catalog import dialog, entries
        mode='CW' if self.mode.get().startswith('CW') else self.mode.get()
        dialog(self.w,entries(modes=(mode,)),self.use_reference)
    def apply_station_parameters(self,row):
        for key in ('tone','mark','shift','baud'):
            if key in row:self.vars[key].set(str(row[key]))
        if 'step' in row:self.frequency_bar.step.set(row['step'])
        if 'olivia_mode' in row:self.olivia_mode.set(row['olivia_mode'])
    def use_reference(self,row):
        from tkinter import messagebox
        from frequency_controls import band_for
        from hf_modes import decoder_settings
        running=bool(self.thread and self.thread.is_alive())
        if running and not self.live_input:
            messagebox.showinfo('Stacja','Najpierw zakończ odtwarzanie WAV.',parent=self.w)
            return False
        dial=row.get('dial_hz',row['frequency'])
        source=self.source.get()
        center=None
        if source.startswith('Malahit'):
            try:
                center=float(self.vars['frequency'].get())
                rate=float(self.vars['rate'].get())
                if not abs(dial-center)<rate*.45:
                    raise ValueError('Poza dostępnym I/Q.')
            except ValueError:
                messagebox.showinfo('Stacja',
                                    'Przestrój Malahita ręcznie i wpisz RF środka w panelu Odbiornik.',
                                    parent=self.w)
                return False
        cfg=decoder_settings(row['mode'],dial,center)
        self.mode.set(cfg['mode'])
        self.show_mode_controls()
        self.vars['frequency'].set(str(dial if source=='Audio / Malahit RX' else cfg['frequency']))
        self.vars['offset'].set(str(cfg['offset']))
        for key in ('tone','mark','shift','baud'):
            self.vars[key].set(str(cfg[key]))
        self.reverse.set(False)
        self.apply_station_parameters(row)
        band=band_for(dial)
        if band in self.band_picker['values']:
            self.band.set(band)
            self.applied_band=band
        with self.preview_lock:
            self.preview=None
        self.spectrum.clear()
        self.update_rf_scale()
        self.frequency_bar.sync(force=True)
        self.result_tuning.sync(force=True)
        label=f"{row['name']} · {dial/1e6:.6f} MHz"
        retuning=self.retuner.timer is not None or (running and not self.stop.is_set())
        self.listening.set(('Żądane: ' if retuning else 'Ustawiono: ')+label)
        if retuning:
            self.retuner.apply(label)
        elif source=='Audio / Malahit RX':
            self.status.set('Ustawiono preset. Dostrój radio ręcznie do częstotliwości z pola MHz.')
        else:
            self.status.set('Ustawiono preset. Włącz odbiór.')
        return True
    def refresh(self):
        try:
            import sounddevice as sd
            devices=sd.query_devices();self.ids=[i for i,d in enumerate(devices) if d['max_input_channels']>=1]
            self.device['values']=[f'{i}: {devices[i]["name"]}' for i in self.ids]
            if self.ids:self.device.current(0)
        except Exception as e:self.status.set('Nie udało się odczytać wejść audio: '+str(e))
    def config(self,*,live=False):
        rate,gain=self.usb_parameters()
        cfg={k:float(v.get()) for k,v in self.vars.items() if k!='gain'}
        cfg['gain']=float(gain.get().replace(',','.'))
        cfg['biastee']=self.biastee.get();cfg['swap']=self.swap.get()
        cfg['olivia_mode']=self.olivia_mode.get()
        cfg.update(self.rsp.config())
        for k in ('rate','frequency','index'):cfg[k]=int(cfg[k])
        cfg.update(source=self.source.get(),auto=self.auto.get(),save=self.save.get(),mode=self.mode.get(),reverse=self.reverse.get(),device=self.ids[self.device.current()] if self.device.current()>=0 else None)
        if cfg['source'].startswith(('RTL','SDRplay')):
            cfg['rate']=int(rate.get())
            if cfg['rate'] not in (240000,960000,1000000):raise ValueError('Próbkowanie RTL/SDRplay: 240000, 960000 lub 1000000 Hz.')
            if live and rate in (self.ft8_rtl_rate,self.ft4_rtl_rate):
                edge=cfg['rate']*.45
                if not -edge<=cfg['offset']<=edge-3000:
                    # A narrower input may no longer cover the saved channel.
                    cfg['frequency']+=round(cfg['offset'])
                    cfg['offset']=0
            if not (1000 if cfg['source'].startswith('SDRplay') else 500000)<=cfg['frequency']<=(2000000000 if cfg['source'].startswith('SDRplay') else 1766000000) or cfg['index']<0:raise ValueError('Sprawdź RF (od 500 kHz dla V4) i indeks USB.')
        self.validate(cfg)
        return cfg
    def validate(self,cfg):
        iq=cfg['source']!='Audio / Malahit RX'
        if cfg['mode']=='MFSK16':
            from mfsk16 import audio_frontend
            audio_frontend(cfg,iq)
            return
        if cfg['mode']=='Olivia':
            from olivia import audio_frontend, executable
            audio_frontend(cfg,iq)
            executable()
            return
        if cfg['mode'].startswith('CW'):Decoder(cfg['rate'],cfg['tone'],cfg['wpm'],cfg['auto'],iq,cfg['offset'])
        else:
            from rtty import Audio,Decoder as RTTY
            if iq and abs(cfg['offset'])>=cfg['rate']/2:raise ValueError('Przesunięcie I/Q poza pasmem.')
            if cfg['mode']=='PSK31':
                from psk31 import Audio as PskAudio, Decoder as PSK31
                PSK31(cfg['tone'])
                if not iq:
                    PskAudio(cfg['rate'])
                    return
            Audio(cfg['rate'],12000 if cfg['mode'] in ('FT8','FT4','JS8','WSPR') else 8000,iq,cfg['offset'])
            if cfg['mode']=='RTTY':RTTY(mark=cfg['mark'],shift=cfg['shift'],baud=cfg['baud'],reverse=cfg['reverse'])
            elif cfg['mode'] in ('FT8','FT4'):
                from ft8_mode import executable
                executable()
            elif cfg['mode']=='WSPR':
                from wspr import executable
                executable()
            elif cfg['mode']=='JS8':
                from js8_mode import executable
                executable()
    def emit(self,kind,data):
        try:self.events.put_nowait((kind,data))
        except queue.Full:self.stop.set()
    def run(self,cfg,fn):
        from tkinter import messagebox
        if self.clock_syncing:return
        if self.thread and self.thread.is_alive():messagebox.showinfo('CW','Najpierw zatrzymaj odbiór CW.',parent=self.w);return
        self.stop.clear();self.running_mode=cfg['mode'];self.status.set('Odbiór '+cfg['mode']+'…')
        self.active_config=dict(cfg)
        with self.listen_lock:self.pending_offset=None;self.pending_tone=None
        self.health.reset()
        with self.preview_lock:self.preview=None
        self.sample_count=0;self.sample_at=0;self.decoded_chars=0
        def worker():
            try:fn()
            except Exception as e:
                self.health.failure(e)
                from diagnostics import write_error
                try:path=write_error('cw',e);self.emit('status',f'{e} — raport: {path}')
                except Exception:self.emit('status',str(e))
            else:self.emit('status','Odbiór '+cfg['mode']+' zakończony.')
            finally:self.stop.set()
        self.thread=threading.Thread(target=worker,daemon=True);self.thread.start()
        return True
    def processor(self,cfg,live=False):
        cfg=dict(cfg)
        mode=cfg['mode']
        timed=mode in ('FT8','FT4','JS8','WSPR')
        iq=cfg['source']!='Audio / Malahit RX';frontend=None;decoder=None
        playback=None
        if live:
            from digital_audio import Playback
            def settings():
                with self.listen_lock:return self.listen_snapshot
            playback=Playback(cfg,settings,lambda text:self.emit('audio',text))
        last_status=[0.]
        preview_buffer=[np.empty(0,dtype=complex if iq else float)];last_preview=[0.];preview_key=[None]
        def publish(value):
            if not value:return
            self.emit('text',value)
            if cfg['save']:
                self.output.mkdir(parents=True,exist_ok=True)
                name='cw' if cfg['mode'].startswith('CW') else cfg['mode'].lower()
                with (self.output/(name+'.txt')).open('a',encoding='utf-8') as f:f.write(value)
        def reset_decoder():
            nonlocal frontend,decoder
            if cfg['mode'].startswith('CW'):
                decoder=Decoder(cfg['rate'],cfg['tone'],cfg['wpm'],cfg['auto'],iq,cfg['offset'])
            elif mode=='MFSK16':
                from mfsk16 import Decoder as MFSK16, audio_frontend
                frontend=audio_frontend(cfg,iq)
                decoder=MFSK16(cfg)
                self.emit('status',f'MFSK16 · oczekiwanie na tekst · środek {cfg["tone"]:g} Hz')
            elif mode=='Olivia':
                from olivia import Decoder as Olivia, audio_frontend
                if decoder is not None:decoder.close()
                frontend=audio_frontend(cfg,iq)
                decoder=Olivia(cfg)
                self.emit('status',f'Olivia {cfg["olivia_mode"]} · oczekiwanie na tekst · ton {cfg["tone"]:g} Hz')
            elif cfg['mode']=='PSK31':
                from psk31 import Audio as PskAudio, Decoder as PSK31
                from rtty import Audio
                frontend=Audio(cfg['rate'],8000,True,cfg['offset']) if iq else PskAudio(cfg['rate'])
                decoder=PSK31(cfg['tone'])
            else:
                from rtty import Audio,Decoder as RTTY
                frontend=Audio(cfg['rate'],12000 if timed else 8000,iq,cfg['offset'])
                if cfg['mode']=='RTTY':
                    decoder=RTTY(mark=cfg['mark'],shift=cfg['shift'],baud=cfg['baud'],reverse=cfg['reverse'])
                elif mode=='WSPR':
                    from wspr import Decoder as WSPR
                    dial=cfg['frequency']+(cfg['offset'] if iq else 0)
                    decoder=WSPR(publish,lambda s:self.emit('status',s),self.stop,live,dial_hz=dial)
                elif mode=='JS8':
                    from js8_mode import Decoder as JS8
                    decoder=JS8(publish,lambda s:self.emit('status',s),self.stop,live)
                else:
                    from ft8_mode import Decoder as SlotDecoder
                    decoder=SlotDecoder(publish,lambda s:self.emit('status',s),self.stop,live,mode=mode)
        reset_decoder()
        def block(a):
            with self.listen_lock:
                wide=iq and self.preview_wide;centered=self.preview_centered
                offset=self.pending_offset if live else None
                tone=getattr(self,'pending_tone',None) if live else None
                if live:self.pending_offset=None;self.pending_tone=None
            if ((offset is not None and offset!=cfg['offset']) or
                (tone is not None and tone!=cfg['tone'])):
                if mode in ('WSPR','JS8'):
                    decoder.finish()
                if offset is not None:cfg['offset']=offset
                if tone is not None:cfg['tone']=tone
                reset_decoder()
                playback.front=None
                last_preview[0]=0.
            if iq and cfg.get('swap'):a=np.asarray(a).conj()
            self.health.feed(a)
            self.sample_count+=len(a);self.sample_at=time.monotonic()
            from digital_spectrum import preview_samples
            if playback:playback.feed(a)
            from digital_preview import fragment
            if wide:preview_input=a;preview_offset=0;preview_rate=cfg['rate']
            else:preview_input,preview_offset=fragment(a,cfg,iq,centered);preview_rate=8000;preview_input=preview_samples(preview_input,cfg['rate'])
            key=(wide,preview_offset,preview_rate)
            if key!=preview_key[0]:preview_buffer[0]=np.empty(0,dtype=complex if iq else float);preview_key[0]=key
            preview_buffer[0]=np.concatenate((preview_buffer[0],preview_input))[-16384:]
            if time.monotonic()-last_preview[0]>=1/PREVIEW_INPUT_HZ:
                last_preview[0]=time.monotonic();shift=cfg['offset']-preview_offset if iq else 0
                if cfg['mode'].startswith('CW'):markers=[(shift if iq else cfg['tone'],'CW')]
                elif cfg['mode']=='RTTY':markers=[(cfg['mark']+shift,'mark'),(cfg['mark']+cfg['shift']+shift,'space')]
                elif cfg['mode']=='PSK31':markers=[(cfg['tone']+shift,'PSK31')]
                elif mode=='Olivia':
                    from olivia import parameters
                    _,bandwidth,center=parameters(cfg)
                    markers=[(shift+center-bandwidth/2,'Olivia'),(shift+center+bandwidth/2,'')]
                elif mode=='MFSK16':
                    from mfsk16 import BANDWIDTH
                    center=cfg['tone']+shift
                    markers=[(center-BANDWIDTH/2,'MFSK16'),(center+BANDWIDTH/2,'')]
                elif mode=='WSPR':
                    from wspr import SEARCH_LOW, SEARCH_HIGH
                    markers=[(shift+SEARCH_LOW,'WSPR'),(shift+SEARCH_HIGH,'')]
                else:markers=[(shift,mode),(3000+shift,'3 kHz')]
                with self.preview_lock:self.preview=(preview_buffer[0].copy(),iq,markers,cfg['mode'],cfg['frequency']+preview_offset if iq else None,cfg['frequency']+cfg['offset'] if iq else None,preview_rate)
            result=decoder.feed(frontend.feed(a) if frontend else a)
            if not timed:publish(result)
            if cfg['mode'].startswith('CW') and time.monotonic()-last_status[0]>1:
                last_status[0]=time.monotonic();self.emit('status',f'CW: {decoder.wpm:.1f} WPM · {decoder.samples/cfg["rate"]:.1f} s próbek')
            elif cfg['mode']=='PSK31' and time.monotonic()-last_status[0]>1:
                last_status[0]=time.monotonic()
                caption=(f'ton {cfg["tone"]+decoder.frequency:.1f} Hz · AFC {decoder.frequency:+.1f} Hz'
                         if decoder.frequency is not None else f'szukanie sygnału w pobliżu {cfg["tone"]:g} Hz')
                self.emit('status','PSK31 · '+caption)
        def finish():
            if playback:playback.close()
            if timed:decoder.finish()
            elif mode in ('PSK31','Olivia','MFSK16'):publish(decoder.finish())
            else:
                n=len(decoder.text);decoder.finish();publish(decoder.text[n:])
        block.finish=finish;return block
    def start(self):
        if not getattr(self,'receiver_available',lambda:True)():
            self.status.set('Zatrzymaj odbiór w pozostałych oknach, także skaner KF.');return
        self.live_input=True
        from tkinter import messagebox
        try:cfg=self.config(live=True)
        except Exception as e:messagebox.showerror('CW',str(e),parent=self.w);return
        if cfg['frequency']!=float(self.vars['frequency'].get()):
            self.vars['offset'].set(str(cfg['offset']))
            self.vars['frequency'].set(str(cfg['frequency']))
        def receive():
            block=self.processor(cfg,live=True)
            try:
                if cfg['source'].startswith(('RTL','SDRplay')):
                    from aviation_ui import rtl_stream
                    rtl_stream(cfg,self.stop,block,lambda s:self.emit('status',s));return
                if cfg['device'] is None:raise ValueError('Wybierz wejście audio.')
                import sounddevice as sd
                iq=cfg['source'] in ('Stereo I/Q','Malahit / stereo I/Q');chunks=queue.Queue(maxsize=50)
                def callback(a,n,t,flags):
                    if flags:self.health.gap(str(flags));self.emit('status','Przerwa audio: '+str(flags))
                    try:chunks.put_nowait(a.copy())
                    except queue.Full:self.health.gap('Przepełnienie bufora audio');self.emit('status','Przepełnienie bufora CW. Odbiór zatrzymany.');self.stop.set()
                with sd.InputStream(device=cfg['device'],samplerate=cfg['rate'],channels=2 if iq else 1,blocksize=max(128,round(cfg['rate']/PREVIEW_MAX_HZ)),callback=callback):
                    while not self.stop.is_set():
                        try:a=chunks.get(timeout=.2)
                        except queue.Empty:continue
                        block(a[:,0]+1j*a[:,1] if iq else a[:,0])
            finally:block.finish()
        return self.run(cfg,receive)
    def open_file(self):
        from tkinter import filedialog,messagebox
        if self.thread and self.thread.is_alive():messagebox.showinfo('CW','Najpierw zatrzymaj odbiór.',parent=self.w);return
        self.live_input=False
        path=filedialog.askopenfilename(parent=self.w,filetypes=[('WAV PCM16','*.wav')])
        if not path:return
        try:
            cfg=self.config()
            with wave.open(path,'rb') as w:
                if w.getsampwidth()!=2 or w.getcomptype()!='NONE' or w.getnchannels() not in (1,2):raise ValueError('Wymagany WAV PCM16 mono/stereo.')
                cfg['rate']=w.getframerate()
                if cfg['mode'] in ('PSK31','FT4','FT8','JS8','WSPR','Olivia','MFSK16') and w.getnchannels()==1:cfg['source']='Audio / Malahit RX'
                if cfg['source']!='Audio / Malahit RX' and w.getnchannels()!=2:raise ValueError('I/Q wymaga WAV stereo; dla audio wybierz Audio / Malahit RX.')
                self.validate(cfg)
        except Exception as e:messagebox.showerror('CW',str(e),parent=self.w);return
        def receive():
            block=self.processor(cfg)
            try:
                with wave.open(path,'rb') as w:
                    while not self.stop.is_set():
                        raw=w.readframes(cfg['rate']//10)
                        if not raw:break
                        a=np.frombuffer(raw,dtype='<i2').reshape(-1,w.getnchannels())/32768
                        block(a[:,0] if cfg['source']=='Audio / Malahit RX' else a[:,0]+1j*a[:,1])
            finally:block.finish()
        self.run(cfg,receive)
    def clear(self):
        from tkinter import messagebox
        if self.thread and self.thread.is_alive():messagebox.showinfo('CW','Zatrzymaj odbiór przed czyszczeniem.',parent=self.w);return
        while True:
            try:self.events.get_nowait()
            except queue.Empty:break
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.configure(state='disabled')
        with self.preview_lock:self.preview=None
        self.spectrum.clear()
    def export(self):
        from tkinter import filedialog,messagebox
        path=filedialog.asksaveasfilename(parent=self.w,defaultextension='.txt',filetypes=[('Tekst UTF-8','*.txt')])
        if path:
            try:Path(path).write_text(self.text.get('1.0','end-1c'),encoding='utf-8')
            except OSError as e:messagebox.showerror('Zapis CW',str(e),parent=self.w)
    def poll_spectrum(self):
        with self.preview_lock:preview=self.preview;self.preview=None
        if preview is None or self.retuner.timer is not None or (self.live_input and self.stop.is_set()):return False
        self.spectrum.update_signal(*preview,paced=True)
        if len(preview)>5 and preview[5] is not None:self.listening.set(f'Nasłuch: {preview[5]/1e6:.6f} MHz')
        elif self.source.get()=='Audio / Malahit RX':self.listening.set('Nasłuch: audio RX · RF ustaw na radiu')
        return True
    def poll(self):
        if self.closed:return
        from receiver_controls import sync_controls
        if self.clock_syncing:self.finish_clock_sync()
        sync_controls(self.w,self.thread,self.stop,busy=self.clock_syncing)
        self.refresh_clock_buttons()
        for _ in range(200):
            try:kind,data=self.events.get_nowait()
            except queue.Empty:break
            if kind=='audio':self.audio_status.set(str(data));continue
            if kind=='text':self.decoded_chars+=len(data.strip());self.text.configure(state='normal');self.text.insert('end',data);self.text.see('end');self.text.configure(state='disabled')
            else:self.status.set(str(data))
        running=bool(self.thread and self.thread.is_alive() and not self.stop.is_set())
        if not running and self.retuner.timer is None and self.listening.get().startswith('Nasłuch:'):
            self.listening.set('Odbiór zatrzymany')
        fresh=self.sample_count and time.monotonic()-self.sample_at<2
        label='napływają' if running and fresh else ('oczekiwanie / brak nowych' if running else 'zatrzymane')
        self.reception.set(f'Próbki: {label} ({self.sample_count:,}) · odczyt: {self.decoded_chars} znaków · {self.mode.get()}')
        self.health_text.set(self.health.summary())
        self.w.after(50,self.poll)
    def close(self):
        self.retuner.cancel();self.audio_test_stop.set()
        self.layout.capture();self.preferences.save({'panes':self.layout.ratios})
        self.closed=True;self.stop.set()
        from receiver_layout import cancel_callbacks
        cancel_callbacks(self.w);self.w.destroy()
