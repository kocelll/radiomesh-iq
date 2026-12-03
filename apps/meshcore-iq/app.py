"""RadioMesh IQ: local, experimental audio-IQ frontend. No transmitter."""
from pathlib import Path
from collections import deque
import os, sys, json, wave, queue, threading, subprocess, tempfile, time, math, shutil
import keys
from meshcore_region import enrich as region_enrich, label as region_label, message_label as region_message_label
from chat import Messages, identity, frame_time, matches_filter
from meshtastic_mode import rtl_rate, adapt
ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT / 'tools/vendor/lora'
if os.name == 'nt': sys.path.insert(0, str(VENDOR))
import numpy as np
from scipy.signal import resample_poly
from aprs import enrich, decode_afsk, fm_audio, read_audio_wav, AudioWindows, LORA_PRESETS, AFSK_PRESETS

OUT = ROOT / 'articles/2026-10-04-malahit-meshcore/sessions'
FROZEN = getattr(sys,'frozen',False)
if FROZEN:
    from platform_paths import user_data
    OUT=user_data()/'sessions'

def read_wav(path):
    with wave.open(str(path), 'rb') as w:
        if w.getnchannels() != 2 or w.getsampwidth() != 2 or w.getcomptype() != 'NONE':
            raise ValueError('Wymagany WAV PCM 16-bit, dwa kanały I/Q (RF z HDSDR).')
        rate = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2)
    return (a[:,0].astype(np.float32) + 1j*a[:,1]) / 32768, rate

class Gate:
    """10-ms energy gate with pre-roll, hang and bounded captures.

    With a LoRa detector a capture also starts on a preamble found below the
    energy threshold and stays open while chirps keep arriving.
    """
    def __init__(self, rate, threshold=10, rolling=False, detector=None):
        from collections import deque
        self.rate, self.threshold = rate, threshold
        self.detector = detector
        pre = 12
        if detector is not None:
            # Detection needs a few preamble symbols: keep at least 8 symbols of pre-roll.
            pre = max(pre, math.ceil(8 * detector.symbol_seconds / .01) + 2)
        self.pre = deque(maxlen=pre)
        self.parts = []; self.quiet = 0; self.noise = None; self.warm = 0
        self.rolling = rolling
        self.samples = self.new_blocks = self.offset = 0
        self.hold_until = 0
        self.trigger = None
        self.preambles = 0
    def feed(self, z):
        self.samples += len(z)
        power = 10*np.log10(float(np.mean(abs(z)**2)) + 1e-20)
        if self.noise is None: self.noise = power
        self.warm += 1
        energy = power > self.noise + self.threshold and self.warm > 15
        preamble = chirps = False
        if self.detector is not None:
            preamble, chirps = self.detector.feed(z)
            if preamble:
                if not self.parts: self.preambles += 1
                # Preamble + header + a short payload; longer packets keep
                # the capture open through the chirp activity below.
                self.hold_until = max(self.hold_until, self.samples + int(48*self.detector.symbol_seconds*self.rate))
        holding = bool(self.parts) and self.samples < self.hold_until
        active = energy or preamble or (bool(self.parts) and (chirps or holding))
        if active and not self.parts:
            self.trigger = 'energy' if energy else 'preamble'
        if not self.parts and not active:
            self.noise = min(power, self.noise + .015)
        result = None
        if active and not self.parts:
            self.parts = list(self.pre)
            self.new_blocks = 0
        if self.parts:
            self.parts.append(z.copy()); self.quiet = 0 if active else self.quiet+1
            self.new_blocks += 1
            finished = self.quiet >= 15 or (not self.rolling and len(self.parts) >= 800)
            if finished or (self.rolling and self.new_blocks >= 100):
                result = self.finish() if finished else self.capture()
                if not finished:
                    # Keep 2.5 s for packets straddling successive one-second submissions.
                    self.parts = self.parts[-250:]
                    self.new_blocks = 0
        self.pre.append(z.copy())
        return result, power
    def finish(self):
        if not self.parts: return None
        z=self.capture()
        self.parts=[];self.quiet=0
        return z

    def capture(self):
        z=np.concatenate(self.parts)
        self.offset=self.samples-len(z)
        return z

    @classmethod
    def live(cls, rate, cfg):
        from multi_eu868 import MODES

        rolling = (cfg.get('multi_mode',MODES[0])==MODES[0]
                   and cfg['protocol'] in ('meshcore','meshtastic')
                   and (1 << cfg['sf'])/cfg['bw'] <= .004096)
        from lora_detect import for_config
        try:detector=for_config(rate,cfg)
        except Exception:detector=None  # the energy gate alone still works
        return cls(rate,cfg['threshold'],rolling=rolling,detector=detector)

    def settings(self, cfg):
        return dict(cfg,live_sample_offset=self.offset) if self.rolling else cfg

def decoder_environment():
    env = os.environ.copy()
    env.update(PYTHONIOENCODING='utf-8', OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')
    if FROZEN:
        env.pop('PYTHONPATH', None)
    elif os.name == 'nt':
        env['PYTHONPATH'] = str(VENDOR)
    return env


def keep_decoder_log(path,cfg):
    """A failing fragment's decoder.log lives in a temporary folder that is removed later:
    keep a copy with the error reports (Narzędzia → Logi błędów) so the cause can be read."""
    try:
        from platform_paths import user_data
        folder=user_data()/'diagnostics';folder.mkdir(parents=True,exist_ok=True)
        target=folder/f"decoder-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns()%1000000:06d}.log"
        text=path.read_text(encoding='utf-8',errors='replace') if path.exists() else '(brak decoder.log)'
        settings=', '.join(f'{k}={cfg[k]}' for k in ('protocol','frequency','sf','bw','multi_mode') if k in cfg)
        target.write_text(settings+'\n\n'+text[-200000:],encoding='utf-8')
        return target
    except OSError:
        return None

def decode(z, rate, cfg, directory, on_records=None):
    if cfg.get('multi_mode','Pojedynczy preset')!='Pojedynczy preset':
        from multi_eu868 import decode_multi
        return decode_multi(z,rate,cfg,directory,decode,on_records=on_records)
    if cfg.get('protocol')=='aprs_afsk':
        audio=fm_audio(z,rate,cfg['offset'],cfg['swap']) if cfg.get('input_kind')=='iq' else np.real(z)
        records=decode_afsk(audio,rate)
        for r in records:
            r['capture_center_hz']=cfg['frequency']
            r['reception_offset_s']=cfg.get('window_start_s',0)+r['audio_offset_s']
        log=f'AFSK 1200 / AX.25: {len(records)} ramek z poprawnym CRC. Bez uwierzytelnienia nadawcy.\n'
        (directory/'decoder.log').write_text(log,encoding='utf-8')
        (directory/'packets.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
        return records,log
    if cfg['swap']: z=z.conj()
    if cfg['offset']:z=z*np.exp(-2j*np.pi*cfg['offset']*np.arange(len(z))/rate)
    target=int(cfg['bw']*2); g=math.gcd(target,rate)
    if target!=rate:z=resample_poly(z,target//g,rate//g)
    z=z.astype(np.complex64,copy=False)
    capture=directory/f"SF{cfg['sf']}_{cfg['bw']/1000:.2f}k_{target//1000}ksps_capture.cf32"
    z.tofile(capture)
    env=decoder_environment()
    env['LORA_PROTOCOLS']=cfg.get('protocol','meshcore')
    # Do not inherit unrelated channel secrets or capture destinations.
    for key in ('LORA_KEYS','LORA_MC_CHANNEL_KEYS','LORA_IDENTITIES','LORA_HARNESS_OUT'):
        env.pop(key,None)
    if keys.PATH.exists():
        keys.load(keys.PATH)  # Fail visibly rather than silently ignoring a damaged key store.
        env['LORA_KEYS']=str(keys.PATH)
    command=[sys.executable,str(Path(__file__).parent/'decoder_entry.py'),str(capture)]
    if FROZEN:
        command=[sys.executable,'--decode',str(capture),str(directory/'decoder.log')]
    returncode=0
    if cfg.get('decoder_mode')=='legacy':
        p=subprocess.run(command,env=env,cwd=directory,
                         capture_output=True,timeout=cfg.get('decode_timeout',45),creationflags=0x08000000 if os.name=='nt' else 0)
        returncode=p.returncode
        log=p.stdout.decode('utf-8',errors='replace')+p.stderr.decode('utf-8',errors='replace')
        if FROZEN and (directory/'decoder.log').exists():
            log=(directory/'decoder.log').read_text(encoding='utf-8')+log
    else:
        from decoder_pool import pool
        try:
            log=pool.run(capture,directory/'decoder.log',env,cfg.get('decode_timeout',45))
        except Exception:
            keep_decoder_log(directory/'decoder.log',cfg)
            raise
        finally:
            capture.unlink(missing_ok=True)
    (directory/'decoder.log').write_text(log,encoding='utf-8')
    capture.unlink(missing_ok=True)
    if returncode or 'Traceback (most recent call last)' in log:
        kept=keep_decoder_log(directory/'decoder.log',cfg)
        raise RuntimeError('Błąd dekodera; sprawdź '+str(kept or directory/'decoder.log'))
    records=[]
    for line in log.splitlines():
        if line.startswith('[PKT] '):
            rec=json.loads(line[6:]);rec['capture_center_hz']=cfg['frequency']
            rec['input_offset_hz']=cfg['offset'];records.append(region_enrich(enrich(adapt(rec))))
    (directory/'packets.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
    return records,log

def main():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    import sounddevice as sd
    if not keys.PATH.exists():keys.save(keys.load())
    from ui_theme import enable_dpi,apply as apply_theme
    enable_dpi()
    from view_layout import fit_window,wrap_toolbar
    app=tk.Tk();app.title('RadioMesh IQ — MeshCore / Meshtastic / APRS')
    fit_window(app,1320,900,980,680)
    style=apply_theme(app)
    from decode_queue import CaptureQueue
    events=queue.Queue();jobs=CaptureQueue();stop=threading.Event();stop.set()
    from receiver_health import Monitor,popup as health_popup
    health=Monitor();health_text=tk.StringVar(value=health.summary())
    def callback_error(kind,error,tb):
        from diagnostics import write_error
        try:report=write_error('interface',error.with_traceback(tb));events.put(('log',f'Błąd interfejsu: {kind.__name__}. Raport: {report}\n'))
        except OSError:events.put(('log','Nie udało się zapisać raportu błędu interfejsu.\n'))
    app.report_callback_exception=callback_error
    visuals=deque(maxlen=1)
    next_preview=0.0
    preview_speed=0
    def preview(z,rate,c):
        nonlocal next_preview
        state['samples']=state.get('samples',0)+len(z)
        state['sample_at']=time.monotonic()
        speed=preview_speed
        if not speed:return
        if c.get('protocol')=='aprs_afsk':c=dict(c,bw=25000)
        now=time.monotonic()
        if now<next_preview:return
        # Keep one recent preview ready between scheduled screen updates.
        next_preview=now+1/(3*speed)
        visuals.append((z[:16384].copy(),rate,c.copy(),state['epoch']))
    closing=threading.Event();state={'thread':None,'stream':None,'count':0,'drops':0,'busy':0,'epoch':0}
    saving=threading.Event();saving.set()
    save_lock=threading.Lock()
    save_next_iq=threading.Event()
    save_failed_iq=threading.Event()
    failed_iq_request=[None]
    session=OUT/time.strftime('%Y%m%d-%H%M%S');session.mkdir(parents=True,exist_ok=True)
    frame=ttk.Frame(app,padding=12);frame.pack(fill='both',expand=True)
    header=ttk.Frame(frame);header.pack(fill='x')
    # Home Pulse style: small caps above one plain-language state line with
    # a breathing status LED. Counters live in pills under the readout.
    import ui_theme
    brand=ttk.Frame(header);brand.pack(side='left')
    ttk.Label(brand,text='RADIOMESH IQ  ·  V46.1 UX53',style='Eyebrow.TLabel',font=('Segoe UI',8,'bold')).pack(anchor='w')
    headline_row=ttk.Frame(brand);headline_row.pack(anchor='w')
    led=tk.Canvas(headline_row,width=16,height=16,highlightthickness=0,bd=0,background=ui_theme.palette()['bg'])
    led.pack(side='left',padx=(0,9),pady=(3,0))
    led_halo=led.create_oval(0,0,16,16,fill=ui_theme.palette()['bg'],outline='')
    led_dot=led.create_oval(4,4,12,12,fill=ui_theme.status_colors()['idle'],outline='')
    headline=tk.StringVar(value='Gotowy do odbioru')
    headline_label=ttk.Label(headline_row,textvariable=headline,style='Headline.TLabel',font=ui_theme.headline_font())
    headline_label.pack(side='left')
    # Who holds the tuner right now (one receiver shared by every view).
    owner_text=tk.StringVar(value='Odbiornik: wolny')
    ttk.Label(headline_row,textvariable=owner_text,style='MainMuted.TLabel').pack(side='left',padx=(14,0),pady=(4,0))
    app.bind('<<RadioMeshThemeChanged>>',lambda event:headline_label.configure(font=ui_theme.headline_font()),add='+')
    led_state=['idle']
    def mix(color,other,amount):
        a=[int(color[i:i+2],16) for i in (1,3,5)];b=[int(other[i:i+2],16) for i in (1,3,5)]
        return '#'+''.join(f'{round(x+(y-x)*amount):02x}' for x,y in zip(a,b))
    def animate_led():
        kind=led_state[0];colors=ui_theme.status_colors();base=colors.get(kind,colors['idle']);bg=ui_theme.palette()['bg']
        if kind=='ok':
            breath=(math.sin(time.monotonic()*2.2)+1)/2
            dot=mix(base,bg,.35*(1-breath));halo=mix(base,bg,.62+.3*(1-breath))
        elif kind=='error':
            on=int(time.monotonic()*1.4)%2==0
            dot=base if on else mix(base,bg,.6);halo=mix(base,bg,.7 if on else .92)
        else:dot=base;halo=mix(base,bg,.8)
        try:
            led.configure(background=bg)
            led.itemconfigure(led_dot,fill=dot);led.itemconfigure(led_halo,fill=halo)
            led.after(70 if kind in ('ok','error') else 600,animate_led)
        except tk.TclError:pass
    led.after(200,animate_led)
    from ui_theme import selector as theme_selector
    theme_box=theme_selector(header)
    # Transceiver look (UX53-r28): UTC clock in the header and a scrolling information bar under it.
    clock_text=tk.StringVar(value='')
    clock_label=ttk.Label(header,textvariable=clock_text,style='Clock.TLabel')
    def tick_clock():
        clock_text.set(time.strftime('%d.%m.%Y  %H:%M:%S UTC',time.gmtime()))
        try:app.after(1000-int(time.time()*1000)%1000+5,tick_clock)
        except tk.TclError:pass
    tick_clock()
    import info_ticker
    def ticker_local_items():
        try:
            packet=live_network.last_packet
            return [f'Ostatni pakiet sieci: {packet}'] if packet else []
        except (NameError,AttributeError):return []
    ticker=info_ticker.Ticker(header,local_items=ticker_local_items)
    ticker_enabled=tk.BooleanVar(value=ticker.settings['enabled'])
    def update_transceiver_chrome(event=None):
        xcvr=ui_theme.is_transceiver()
        if xcvr and not clock_label.winfo_manager():clock_label.pack(side='right',padx=6,after=theme_box)
        elif not xcvr and clock_label.winfo_manager():clock_label.pack_forget()
        show=xcvr and ticker.settings['enabled']
        if ticker_enabled.get()!=ticker.settings['enabled']:ticker_enabled.set(ticker.settings['enabled'])
        if show and not ticker.winfo_manager():
            ticker.pack(side='bottom',fill='x',pady=(6,0),before=brand);ticker.after(300,ticker.refresh,True)
        elif not show and ticker.winfo_manager():ticker.pack_forget()
    ticker.on_visibility=update_transceiver_chrome
    app.bind('<<RadioMeshThemeChanged>>',update_transceiver_chrome,add='+')
    app.after(0,update_transceiver_chrome)
    navigation=ttk.Frame(frame);navigation.pack(fill='x',pady=(8,0))
    # Three entries; the older module windows stay under "Więcej" until they move into Radio.
    # The highlighted entry is the window you are in (not a fixed accent): main window = Sieci / APRS.
    nav_buttons={}
    for key,text,action,pad in (('radio','Radio · KF / VHF / UHF',lambda:open_scanner('Radio'),0),
                                ('mesh','Sieci / APRS',lambda:show_view('mesh'),6),
                                ('aviation','Lotnictwo / mapa',lambda:open_aviation(),0),
                                ('broadcast','Radio FM · DAB+',lambda:open_broadcast(),6)):
        nav_buttons[key]=ttk.Button(navigation,text=text,command=action);nav_buttons[key].pack(side='left',padx=pad)
    def mark_nav(key):
        for name,button in nav_buttons.items():
            try:button.configure(style='Accent.TButton' if name==key else 'TButton')
            except tk.TclError:pass
    def follow_window(window,key):
        """Highlight `key` whenever this window gets the keyboard focus (it was clicked or raised)."""
        def focus(event):
            try:
                if event.widget.winfo_toplevel() is window:mark_nav(key)
            except (tk.TclError,AttributeError,KeyError):pass
        window.bind('<FocusIn>',focus,add='+');window.bind('<Activate>',focus,add='+')
    # One window (UX53-r21): Radio and Lotnictwo are views of the main window; the highlighted
    # button is the view on screen.
    current_view=['mesh']
    app.bind('<FocusIn>',lambda e:mark_nav(current_view[0]),add='+')
    mark_nav('mesh')
    more=ttk.Menubutton(navigation,text='Więcej ▾');more.pack(side='left',padx=6)
    more_menu=tk.Menu(more,tearoff=False);more['menu']=more_menu
    # UX53-r22: what is still separate on top, the older windows (covered by Radio) below.
    more_menu.add_command(label='Inne odbiory',state='disabled')
    for label,action in (('Dekodery audio / I/Q',lambda:open_cw()),('SSTV',lambda:open_sstv()),('Radiosondy',lambda:open_radiosondes())):
        more_menu.add_command(label=label,command=action)
    more_menu.add_separator()
    more_menu.add_command(label='Starsze okna — to samo robi widok Radio',state='disabled')
    for label,action in (('Skaner KF / VHF / UHF',lambda:open_scanner()),('Nasłuch KF',lambda:open_scanner('KF')),
                         ('Nasłuch VHF',lambda:open_scanner('VHF')),('Nasłuch UHF',lambda:open_scanner('UHF'))):
        more_menu.add_command(label=label,command=action)
    more_menu.add_separator()
    more_menu.add_checkbutton(label='Pasek informacji (motyw Transceiver)',variable=ticker_enabled,
                              command=lambda:ticker.set_enabled(ticker_enabled.get()))
    wrap_toolbar(navigation)
    # Update notice (UX53-r39): newer release on GitHub -> bar under the navigation, no auto-install.
    import update_check
    update_banner=update_check.install(frame,after=navigation)
    update_enabled=tk.BooleanVar(value=update_check.enabled())
    more_menu.add_separator()
    more_menu.add_checkbutton(label='Sprawdzaj aktualizacje (raz dziennie, GitHub)',variable=update_enabled,
                              command=lambda:update_check.set_enabled(update_enabled.get()))
    more_menu.add_command(label='Sprawdź aktualizacje teraz',command=lambda:update_banner.check(manual=True))
    def open_instruction():
        from platform_paths import resource
        window=tk.Toplevel(app);window.title('RadioMesh IQ — instrukcja')
        fit_window(window,900,720)
        panel=ttk.Frame(window,padding=12);panel.pack(fill='both',expand=True)
        scroll=ttk.Scrollbar(panel);scroll.pack(side='right',fill='y')
        text=tk.Text(panel,wrap='word',font=('Segoe UI',9),padx=14,pady=12,yscrollcommand=scroll.set)
        text.pack(fill='both',expand=True);scroll.configure(command=text.yview)
        text.insert('1.0',resource('INSTRUKCJA-v46.1-jeden-plik.txt').read_text(encoding='utf-8-sig'))
        text.configure(state='disabled')
        ttk.Button(window,text='Zamknij',command=window.destroy).pack(pady=(0,10))
    ttk.Button(header,text='Instrukcja',command=open_instruction).pack(side='right',padx=8)
    stop_all_button=ttk.Button(header,text='Zatrzymaj odbiór',command=lambda:stop_all())
    stop_all_button.pack(side='right',padx=4)
    save_badge=tk.StringVar(value='Zapis sesji: włączony')
    ttk.Label(header,textvariable=save_badge).pack(side='right',padx=8)
    quickbar=ttk.Frame(frame);quickbar.pack(fill='x',pady=(8,0))
    receiver_readout=ttk.Frame(quickbar);receiver_readout.pack(side='left',padx=(2,14))
    controls=ttk.LabelFrame(frame,text='Odbiornik i kanał',padding=8);controls.pack(fill='x',pady=(8,0))
    selector=ttk.Frame(controls);selector.pack(fill='x')
    advanced=ttk.Frame(controls,padding=(0,8))
    protocol=tk.StringVar(value='meshcore')
    ttk.Label(selector,text='Sieć / protokół:').pack(side='left',padx=(0,4))
    protocol_box=ttk.Combobox(selector,textvariable=protocol,values=['meshcore','meshtastic','meshcom','lora_aprs','aprs_afsk'],state='readonly',width=14)
    protocol_box.pack(side='left',padx=(0,8))
    from multi_eu868 import MODES,validate,profiles as modem_profiles
    multi_mode=tk.StringVar(value=MODES[0])
    diagnostic_rtl=tk.BooleanVar(value=False)
    ttk.Label(advanced,text='Dekoder LoRa C++ · MeshCore / Meshtastic / APRS',wraplength=340).pack(anchor='w')
    ttk.Label(selector,text='Tryb odbioru:').pack(side='left',padx=(0,4))
    multibox=ttk.Combobox(selector,textvariable=multi_mode,values=MODES,state='readonly',width=24);multibox.pack(side='left',fill='x',expand=True)
    ttk.Checkbutton(advanced,text='Diagnostyka RTL — zapis I/Q do analizy',variable=diagnostic_rtl).pack(anchor='w')
    diagnostic_seconds=tk.StringVar(value='5 min — I/Q po filtracji')
    ttk.Combobox(advanced,textvariable=diagnostic_seconds,values=['30 s — przed i po filtracji','1 min — I/Q po filtracji','5 min — I/Q po filtracji'],state='readonly',width=32).pack(anchor='w',pady=4)
    ttk.Label(advanced,text='Rozmiar zależy od pasma: 30 s do 300 MB; 1 min do 480 MB; 5 min do 2,4 GB. Stop kończy zapis wcześniej.').pack(anchor='w')
    ttk.Label(advanced,text='Pakiety pojawiają się po zakończeniu transmisji.',wraplength=340).pack(anchor='w',pady=4)
    row=ttk.Frame(controls);row.pack(fill='x',pady=8)
    source=tk.StringVar(value='Malahit / audio IQ')
    sourcebox=ttk.Combobox(row,textvariable=source,values=['Malahit / audio IQ','RTL-SDR V3 (USB)','RTL-SDR V4 (USB)','SDRplay USB','Własne urządzenie — audio I/Q','Audio FM / Malahit RX (AFSK)'],state='readonly',width=31)
    sourcebox.pack(side='left',padx=4)
    device=ttk.Combobox(row,width=30,state='readonly');device.pack(side='left',fill='x',expand=True)
    from sdrplay_controls import Controls
    rsp=Controls(controls,source)
    ids=[]
    def refresh():
        try:
            previous=device.get();ids.clear();names=[]
            for i,d in enumerate(sd.query_devices()):
                if d['max_input_channels']>=(1 if source.get().startswith('Audio FM') else 2):
                    ids.append(i);names.append(f"{i}: {d['name']} [{sd.query_hostapis(d['hostapi'])['name']}]")
            device['values']=names
            if names:
                matches=[i for i,n in enumerate(names) if ('malahit' in n.lower()) and (('rx' in n.lower()) if source.get().startswith('Audio FM') else ('iq' in n.lower() or 'spectre' in n.lower()))]
                choice=names.index(previous) if previous in names else (next((i for i in matches if 'WASAPI' in names[i]),matches[0] if matches else 0) if source.get().startswith('Malahit') else 0)
                device.current(choice)
            else:
                device.set('');events.put(('status','Brak dwukanałowych wejść audio. Włącz wejście stereo I/Q w systemie.'))
        except Exception as e: messagebox.showerror('Urządzenia',str(e))
    ttk.Button(row,text='Odśwież wejścia',command=refresh).pack(side='left',padx=8)
    from alternating_rx import MODES as ALTERNATING_MODES
    alternating=tk.BooleanVar(value=False)
    alternating_frequency=tk.StringVar(value='14,074 MHz')
    alternating_mode=tk.StringVar(value='FT8')
    mesh_seconds=tk.StringVar(value='10')
    other_seconds=tk.StringVar(value='5')
    alternating_panel=ttk.Frame(controls)
    alternating_fields=ttk.Frame(alternating_panel)
    alternating_fields.pack(fill='x')
    for column,(label,value,width) in enumerate((
        ('Drugie pasmo',alternating_frequency,15),('Emisja',alternating_mode,6),
        ('EU868 [s]',mesh_seconds,6),('Drugie pasmo [s]',other_seconds,6),
    )):
        ttk.Label(alternating_fields,text=label).grid(row=0,column=column,sticky='w',padx=4)
        if value is alternating_mode:
            item=ttk.Combobox(alternating_fields,textvariable=value,values=ALTERNATING_MODES,state='readonly',width=width)
        else:
            item=ttk.Entry(alternating_fields,textvariable=value,width=width)
        item.grid(row=1,column=column,sticky='ew',padx=4)
        if value is other_seconds:other_seconds_entry=item
    alternating_help=tk.StringVar()
    ttk.Label(alternating_panel,textvariable=alternating_help,wraplength=390).pack(anchor='w',padx=4,pady=3)
    def update_alternating_fields(*_):
        timed=alternating_mode.get() in ('FT8','FT4')
        other_seconds_entry.configure(state='disabled' if timed else 'normal')
        explanation=(' Drugie pasmo: jedno okno UTC. Czas EU868 może się wydłużyć do następnego okna.'
                     if timed else '')
        alternating_help.set('Jeden RTL-SDR V4 przełącza pasma. W danej chwili odbiera jedno pasmo.'+explanation)
    def toggle_alternating():
        if alternating.get():
            alternating_panel.pack(fill='x',after=alternating_check)
        else:
            alternating_panel.pack_forget()
    alternating_check=ttk.Checkbutton(controls,text='Odbiór naprzemienny · EU868 i drugie pasmo',
                                      variable=alternating,command=toggle_alternating)
    alternating_check.pack(anchor='w',padx=4)
    alternating_mode.trace_add('write',update_alternating_fields)
    update_alternating_fields()
    rtlrow=ttk.Frame(advanced);rtlrow.pack(fill='x')
    rtlvars={}
    biastee=tk.BooleanVar(value=False)
    auto_gain=tk.BooleanVar(value=True)
    for key,label,default in [('rtl_index','RTL: indeks USB','0'),('gain','Gain [dB]','20.7'),('ppm','Korekcja PPM','0')]:
        ttk.Label(rtlrow,text=label).pack(side='left',padx=4)
        rtlvars[key]=tk.StringVar(value=default)
        ttk.Entry(rtlrow,textvariable=rtlvars[key],width=7).pack(side='left')
        if key=='gain':
            ttk.Checkbutton(rtlrow,text='Auto gain',variable=auto_gain).pack(side='left',padx=(4,8))
    ttk.Label(advanced,text='Auto gain: program sam koryguje gain RTL między pakietami (krótki restart odbioru). Wpisany gain jest punktem startowym.').pack(anchor='w',padx=4)
    ttk.Label(advanced,text='RTL: USB 1 MS/s; BW 62,5 / 125 / 250 / 500 kHz').pack(anchor='w',padx=4)
    ttk.Checkbutton(advanced,text='Bias-Tee — zasilanie anteny RTL (przy Start)',variable=biastee).pack(anchor='w')
    settings=ttk.Frame(advanced);settings.pack(fill='x')
    variables={}
    for i,(key,label,default) in enumerate([('frequency','Środek RF [Hz]','869618000'),('rate','Próbkowanie [Hz]','192000'),('bw','BW [Hz]','62500'),('sf','SF','8'),('offset','Przesunięcie I/Q [Hz]','26000'),('threshold','Próg ponad szum [dB]','10')]):
        cell=ttk.Frame(settings);cell.grid(row=i//3,column=i%3,padx=4,pady=3,sticky='ew')
        settings.columnconfigure(i%3,weight=1)
        ttk.Label(cell,text=label).pack(anchor='w');variables[key]=tk.StringVar(value=default)
        entry=ttk.Entry(cell,textvariable=variables[key],width=17);entry.pack(fill='x')
        cell.input_entry=entry
    swap=tk.BooleanVar(value=False)
    audio_channel=tk.StringVar(value='Lewy / mono')
    audiorow=ttk.Frame(advanced);audiorow.pack(fill='x')
    ttk.Label(audiorow,text='AFSK: kanał audio WAV / wejścia FM:').pack(side='left')
    ttk.Combobox(audiorow,textvariable=audio_channel,values=['Lewy / mono','Prawy'],state='readonly',width=18).pack(side='left',padx=6)
    ttk.Label(audiorow,text='Audio FM: mono/stereo. I/Q: stereo + demodulacja FM. LoRa wymaga I/Q.').pack(side='left')
    source_hint=tk.StringVar(value='Malahit: wybierz wejście IQ, ustaw częstotliwość na radiu. Offset zależy od sygnału.')
    active_source=[source.get()]
    rtl_defaults_applied=[False]
    def source_changed(event=None,clear=True):
        if state['thread'] and state['thread'].is_alive():
            source.set(active_source[0]);messagebox.showinfo('Źródło','Zatrzymaj odbiór przed zmianą urządzenia.');return
        rtl=source.get().startswith(('RTL','SDRplay'))
        if rtl and not rtl_defaults_applied[0]:
            variables['threshold'].set('4')
            rtl_defaults_applied[0]=True
        variables['rate'].set(str(rtl_rate(int(variables['bw'].get()))) if rtl else ('48000' if source.get().startswith('Audio FM') else '192000'))
        variables['offset'].set('26000' if source.get().startswith('Malahit') else '0')
        device.configure(state='disabled' if rtl else 'readonly')
        source_hint.set('RTL-SDR V3/V4: bezpośredni odbiór USB; częstotliwość przestraja tuner.' if rtl else ('Własne urządzenie: wybierz stereo I/Q (I=lewy, Q=prawy), ustaw obsługiwane próbkowanie i częstotliwość w źródle. Dźwięk FM/SSB nie wystarczy; to nie sterownik USB HackRF/SDRplay.' if source.get().startswith('Własne') else 'Malahit: wybierz wejście IQ, ustaw częstotliwość na radiu. Offset zależy od sygnału.'))
        if source.get().startswith('SDRplay'):source_hint.set('SDRplay: bezpośredni odbiór USB przez API 3.15. Wykryj RSP i wybierz antenę; Gain RTL jest pomijany.')
        active_source[0]=source.get()
        if source.get().startswith('Audio FM'):
            source_hint.set('AFSK: wejście audio po demodulacji FM, np. Malahit RX. Wybierz aprs_afsk; 48 kHz, kanał lewy/mono lub prawy. Wyłącz efekty audio. Częstotliwość ustaw na radiu.')
        refresh()
        if clear:clear_screen()
    sourcebox.bind('<<ComboboxSelected>>',source_changed)
    ttk.Label(advanced,textvariable=source_hint,wraplength=1080).pack(anchor='w')
    from presets import PRESETS
    presetrow=ttk.Frame(controls);presetrow.pack(fill='x',pady=4)
    ttk.Label(presetrow,text='Kanał (preset):').pack(side='left')
    preset_names=['Własne ustawienia']+[f"{p['title']} — {p['frequency']} MHz / SF{p['spreading_factor']} / BW{p['bandwidth']} / CR4/{p['coding_rate']}" for p in PRESETS]
    preset=ttk.Combobox(presetrow,values=preset_names,state='readonly',width=40);preset.current(0);preset.pack(side='left',padx=6,fill='x',expand=True)
    preset_info=tk.StringVar(value='Lista MeshCore z 04.10.2026. CR informacyjnie — dekoder odczytuje go z ramki.')
    active_presets=list(PRESETS)
    def change_protocol(event=None,clear=True):
        if state['thread'] and state['thread'].is_alive():
            protocol.set(state.get('protocol','meshcore'))
            messagebox.showinfo('Protokół','Zatrzymaj odbiór przed zmianą protokołu.');return
        multi_mode.set(MODES[0])
        from meshtastic_mode import PRESETS as MT_PRESETS
        from meshcom import PRESETS as MESHCOM_PRESETS
        active_presets[:]=({'meshtastic':MT_PRESETS,'meshcom':MESHCOM_PRESETS,'lora_aprs':LORA_PRESETS,'aprs_afsk':AFSK_PRESETS}.get(protocol.get(),PRESETS))
        preset['values']=['Własne ustawienia']+[p['title']+(f" — {p['frequency']} MHz" if 'frequency' in p else ' — częstotliwość ustaw osobno')+f" / SF{p['spreading_factor']} / BW{p['bandwidth']} / CR4/{p['coding_rate']}" for p in active_presets]
        preset.current(0)
        preset_info.set('Meshtastic: Warszawa wiki.868.band — MediumFast EU868, 869.525 MHz, BW250/SF9/CR4/5; MediumFast AQ==, PLwaw AA==. Preset ogólny ustawia tylko BW/SF.' if protocol.get()=='meshtastic' else 'Presety MeshCore: częstotliwość/BW/SF. CR z nagłówka.')
        if protocol.get()=='meshcom':preset_info.set('MeshCom 4: 433,175 MHz, SF11 / 250 kHz / CR 4/6 (Belgia: SF10 / 125 kHz). Tekst, pozycje i grupy; suma kontrolna FCS sprawdzana, nadawca bez uwierzytelnienia.')
        if protocol.get()=='lora_aprs':preset_info.set('LoRa APRS: wybierz I/Q, zastosuj preset i sprawdź parametry lokalnej sieci. Brak szyfrowania i uwierzytelnienia znaków.')
        if protocol.get()=='aprs_afsk':preset_info.set('APRS AFSK: 1200 bit/s, tony 1200/2200 Hz, AX.25 UI. Audio FM/Malahit RX albo I/Q z demodulacją FM. BW/SF LoRa nie obowiązują.')
        for index in (2,3,5):settings.winfo_children()[index].input_entry.configure(state='disabled' if protocol.get()=='aprs_afsk' else 'normal')
        keybutton.configure(state='disabled' if protocol.get() in ('lora_aprs','aprs_afsk','meshcom') else 'normal')
        if clear:clear_screen()
        if event is not None and protocol.get()=='meshcom':
            # MeshCom has one common EU channel: picking the protocol tunes to it at once.
            preset.current(1);apply_preset()
    protocol_box.bind('<<ComboboxSelected>>',change_protocol)
    ttk.Label(advanced,textvariable=preset_info,wraplength=1080).pack(anchor='w')
    def apply_preset():
        if state['thread'] and state['thread'].is_alive():
            messagebox.showinfo('Preset','Zatrzymaj odbiór przed zmianą presetu.');return
        multi_mode.set(MODES[0])
        index=preset.current()-1
        if index<0:
            preset_info.set('Własne ustawienia: wpisz częstotliwość, BW i SF w polach powyżej.');clear_screen();return
        p=active_presets[index];bw=int(float(p['bandwidth'])*1000)
        if protocol.get()=='aprs_afsk':
            variables['frequency'].set(str(round(float(p['frequency'])*1000000)))
            variables['offset'].set('0')
            if source.get().startswith('Audio FM'):variables['rate'].set('48000')
            elif source.get().startswith(('RTL','SDRplay')):variables['rate'].set('250000')
            preset_info.set('Zastosowano APRS AFSK 1200, 144.800 MHz. Dla audio/IQ przestrój radio ręcznie. BW/SF nie dotyczą AFSK.');clear_screen();return
        rtl=source.get().startswith(('RTL','SDRplay'))
        rate=rtl_rate(bw) if rtl else int(variables['rate'].get())
        offset=0 if rtl else float(variables['offset'].get())
        if (rate<bw*1.2 or abs(offset)+bw/2>=rate/2) and not source.get().startswith(('Malahit','Własne')):
            messagebox.showinfo('Za wąskie wejście I/Q','Preset nie mieści się w aktualnym paśmie I/Q. Zwiększ obsługiwane próbkowanie lub skoryguj przesunięcie. Ustawienia pozostają bez zmian.');return
        if 'frequency' in p:variables['frequency'].set(str(round(float(p['frequency'])*1000000)))
        if rtl:variables['rate'].set(str(rate));variables['offset'].set('0')
        variables['bw'].set(str(bw));variables['sf'].set(str(p['spreading_factor']))
        preset_info.set(f"Zastosowano: {p['title']}. CR4/{p['coding_rate']} informacyjnie. Malahit przestrój ręcznie; RTL dostroi się po Start.")
        clear_screen()
    ttk.Button(presetrow,text='Zastosuj preset',command=apply_preset).pack(side='left')
    def preset_selected(event=None):
        preset_info.set('Preset jeszcze niezastosowany — aktywne: '+variables['frequency'].get()+' Hz / BW '+variables['bw'].get()+' Hz / SF '+variables['sf'].get()+'.')
        apply_preset()
    preset.bind('<<ComboboxSelected>>',preset_selected)
    def multi_changed(event=None,clear=True):
        if state['thread'] and state['thread'].is_alive():
            multi_mode.set(state.get('multi_mode',MODES[0]));messagebox.showinfo('Tryb','Zatrzymaj odbiór przed zmianą trybu.');return
        if multi_mode.get()!=MODES[0]:
            malahit=source.get().startswith('Malahit')
            saved_input={k:variables[k].get() for k in ('frequency','rate','offset','bw')}
            selected_mode=multi_mode.get()
            protocol.set('meshtastic' if multi_mode.get()==MODES[2] else 'meshcore')
            change_protocol();multi_mode.set(selected_mode)
            keybutton.configure(state='normal')
            for index in (2,3,5):settings.winfo_children()[index].input_entry.configure(state='normal')
            variables['frequency'].set('869525000');variables['offset'].set('0')
            variables['bw'].set('400000');variables['rate'].set('500000');variables['threshold'].set('4')
            if malahit:
                for k,v in saved_input.items():variables[k].set(v)
            preset.current(0)
            preset_info.set(f'{len(modem_profiles(multi_mode.get()))} profili EU868, 869.400–869.650 MHz. RTL: wspólne I/Q 500 kS/s, do 2 dekoderów; pełna lista w instrukcji MULTI-v14.md. BW/SF powyżej nie wybierają profilu w tym trybie.')
            if malahit:preset_info.set('Malahit: próba wielu presetów bez blokady pasma. Zachowano częstotliwość, próbkowanie i offset. Kanały poza rzeczywistym pasmem I/Q mogą nie zostać odkodowane.')
        else:
            variables['bw'].set('62500');change_protocol()
        if clear:clear_screen()
    multibox.bind('<<ComboboxSelected>>',multi_changed)
    ttk.Checkbutton(advanced,text='Odwróć widmo (zamiana I/Q)',variable=swap).pack(anchor='w',pady=6)
    ttk.Label(advanced,text='RTL: częstotliwość przestraja tuner. Malahit: ustaw ją na radiu. CR z nagłówka LoRa.').pack(anchor='w')
    advanced_open=tk.BooleanVar(value=False)
    def toggle_advanced():
        if advanced_open.get():
            advanced.pack_forget();advanced_open.set(False);advanced_button.configure(text='Ustawienia zaawansowane ▾')
        else:
            advanced.pack(fill='x',after=advanced_button);advanced_open.set(True);advanced_button.configure(text='Zwiń ustawienia zaawansowane ▴')
    advanced_button=ttk.Button(selector,text='Ustawienia zaawansowane ▾',command=toggle_advanced)
    advanced_button.pack(side='right')
    status=tk.StringVar(value='Gotowy. Ustaw częstotliwość na odbiorniku.')
    status_label=ttk.Frame(frame);status_label.pack(fill='x',pady=(3,5))
    status_row=ttk.Frame(status_label);status_row.pack(fill='x')
    receiver_status=tk.StringVar()
    receiver_diagnostics=tk.StringVar()
    receiver_label=ttk.Label(status_row,textvariable=receiver_status,style='MainMuted.TLabel')
    activity_status=tk.StringVar(value=' ')
    status_details=ttk.Frame(status_label)
    receiver_warning=tk.StringVar()
    detail_labels=[
        ttk.Label(status_details,textvariable=activity_status,style='MainMuted.TLabel'),
        ttk.Label(status_details,textvariable=status),
        ttk.Label(status_details,textvariable=receiver_diagnostics),
        ttk.Label(status_details,textvariable=receiver_warning),
    ]
    for label in detail_labels[:-1]:label.pack(fill='x')
    def resize_diagnostics(event):
        for label in detail_labels:label.configure(wraplength=event.width)
    status_details.bind('<Configure>',resize_diagnostics)
    warning_pending=False
    def update_diagnostic_button():
        expanded=bool(status_details.winfo_manager())
        caption='Diagnostyka · uwaga' if warning_pending else 'Diagnostyka'
        diagnostic_button.configure(text=caption+(' ▴' if expanded else ' ▾'))
    def toggle_status_details():
        nonlocal warning_pending
        if status_details.winfo_manager():status_details.pack_forget()
        else:
            warning_pending=False
            status_details.pack(fill='x',pady=4)
        update_diagnostic_button()
    diagnostic_button=ttk.Button(status_row,text='Diagnostyka ▾',command=toggle_status_details);diagnostic_button.pack(side='right')
    # Counters as pills instead of one long status sentence.
    pills=ttk.Frame(status_row);pills.pack(side='left',fill='x',expand=True)
    pill_widgets={}
    for key in ('frames','messages','queue','drops','gain'):
        pill_widgets[key]=ttk.Label(pills,style='Pill.TLabel')
    pill_shown={}
    def set_pill(key,text,style='Pill.TLabel'):
        widget=pill_widgets[key];current=pill_shown.get(key)
        if text is None:
            if current is not None:widget.pack_forget();pill_shown[key]=None
            return
        if current!=(text,style):
            widget.configure(text=text,style=style)
            if current is None:
                widget.pack_forget()
                for other in ('frames','messages','queue','drops','gain'):
                    if pill_shown.get(other) is not None:pill_widgets[other].pack_forget()
                pill_shown[key]=(text,style)
                for other in ('frames','messages','queue','drops','gain'):
                    if pill_shown.get(other) is not None:pill_widgets[other].pack(side='left',padx=(0,6))
            pill_shown[key]=(text,style)
    def ago(seconds):
        seconds=max(0,int(seconds))
        if seconds<10:return 'przed chwilą'
        if seconds<60:return f'{seconds} s temu'
        if seconds<3600:return f'{seconds//60} min temu'
        return f'{seconds//3600} h {seconds%3600//60} min temu'
    def update_pulse(running):
        stopping=running and stop.is_set()
        total=len(frame_records)+state.get('trimmed_frames',0)
        last=None
        if frame_records:
            try:last=float(next(reversed(frame_records.values())).get('received_at'))
            except (TypeError,ValueError,StopIteration):last=None
        queued=jobs.qsize();drops=state.get('drops',0)
        failure=state.get('last_error')
        if not running and failure:
            source_name,detail=failure;lowered=detail.lower()
            short=source_name.split(' (')[0]
            if any(word in lowered for word in ('no supported devices','usb_open','not found','nie znaleziono','no such device')):
                text=f'{short} nie odpowiada – sprawdź podłączenie USB'
            else:text=f'{short}: błąd odbioru – szczegóły w Diagnostyce'
            kind='error'
        elif not running:
            kind='idle';text='Gotowy do odbioru' if not total else f'Odbiór zatrzymany · {total} ramek w tej sesji'
        elif stopping:kind,text='warn','Zatrzymywanie odbioru'
        elif warning_pending or drops or queued>8:kind,text='warn','Odbiór działa – są uwagi'
        elif last:kind,text='ok',f'Odbiór działa · ostatnia ramka {ago(time.time()-last)}'
        else:kind,text='ok','Odbiór działa · czekam na pakiety'
        # Header follows the view on screen (UX53-r22): Radio and Lotnictwo report their own state.
        view=view_pulse()
        if view:kind,text=view
        owners=tuner_users()
        owner='Odbiornik: '+(', '.join(owners) if owners else 'wolny')
        if owner_text.get()!=owner:owner_text.set(owner)
        stop_all_button.state(['!disabled'] if owners else ['disabled'])
        led_state[0]=kind
        if headline.get()!=text:headline.set(text)
        set_pill('frames',f'Ramki  {total}','PillOk.TLabel' if total else 'Pill.TLabel')
        set_pill('messages',f'Wiadomości  {len(messages.items)}')
        set_pill('queue',f'W kolejce  {queued}' if queued else None,'PillWarn.TLabel' if queued>8 else 'Pill.TLabel')
        set_pill('drops',f'Utracone  {drops}' if drops else None,'PillError.TLabel')
        source=(state.get('receiver_config') or {}).get('source','') if running else ''
        if source.startswith('RTL'):
            gain=(state.get('receiver_config') or {}).get('gain')
            try:gain_text=f'{float(rtlvars["gain"].get()):g} dB'
            except ValueError:gain_text=f'{gain} dB'
            set_pill('gain',f'Gain  {gain_text}'+(' · auto' if auto_gain.get() else ''))
        else:set_pill('gain',None)
    receiver_label.bind('<Configure>',lambda event:receiver_label.configure(wraplength=event.width))
    def mark_receiver_warning(*_):
        nonlocal warning_pending
        message=status.get()
        if any(word in message.lower() for word in ('błąd','nie udało','bufor dekodera pełny')):
            receiver_warning.set('Ostatnia uwaga · '+message)
            detail_labels[-1].pack(fill='x')
            warning_pending=not status_details.winfo_manager()
            update_diagnostic_button()
    status.trace_add('write',mark_receiver_warning)
    from view_layout import Fold
    def toggle_radio():
        if view_expanded[0]:
            expand_map(False)
            if not radio_fold.hidden:return
        radio_fold.toggle();radio_button.configure(text='Odbiornik ▾' if radio_fold.hidden else 'Odbiornik ▴')
        if not radio_fold.hidden:
            if hasattr(controls,'_dock_target'):controls.pack(in_=controls._dock_target,fill='x',pady=6)
            else:controls.pack(before=status_label,fill='x',pady=(8,0))
    radio_button=ttk.Button(quickbar,text='Odbiornik ▴',command=toggle_radio);radio_button.pack(side='left',padx=8)
    from bias_toggle import bias_toggle
    bias_toolbar=bias_toggle(quickbar,biastee,busy=lambda:bool(state['thread'] and state['thread'].is_alive()),status=lambda text:status.set(text))
    bias_toolbar.pack(side='left',padx=6,after=radio_button)
    ttk.Button(quickbar,text='Start',width=9,command=lambda:start(),style='Start.TButton').pack(side='left',padx=4,before=radio_button)
    ttk.Button(quickbar,text='Stop',width=9,command=lambda:stop_rx()).pack(side='left',padx=4,before=radio_button)
    def toggle_tools():
        if view_expanded[0]:
            expand_map(False)
            if not tools_fold.hidden:return
        tools_fold.toggle();tools_button.configure(text='Narzędzia ▾' if tools_fold.hidden else 'Narzędzia ▴')
    tools_button=ttk.Button(quickbar,text='Narzędzia ▾',command=toggle_tools);tools_button.pack(side='left')
    buttons=ttk.LabelFrame(frame,text='Pliki i ustawienia',padding=6);buttons.pack(fill='x')
    coverage=tk.StringVar()
    coverage_row=ttk.Frame(frame);coverage_row.pack(fill='x')
    coverage_label=ttk.Label(coverage_row,textvariable=coverage)
    coverage_row.bind('<Configure>',lambda event:coverage_label.configure(wraplength=event.width))
    def update_coverage(*args):
        warning=''
        if source.get().startswith(('Malahit','Własne')) and protocol.get()!='aprs_afsk':
            try:
                rate=float(variables['rate'].get());bw=float(variables['bw'].get());offset=float(variables['offset'].get())
                if abs(offset)+bw/2>=rate/2:
                    warning=f'Niepełne pasmo: wejście I/Q {rate/1000:g} kHz, kanał {bw/1000:g} kHz, przesunięcie {offset/1000:g} kHz. Odbiór można uruchomić, ale część kanału jest poza wejściem i dekodowanie może się nie udać.'
                elif rate<bw*1.2:warning='Mały zapas pasma I/Q względem kanału. Odbiór można uruchomić; skuteczność zależy od rzeczywistego pasma radia.'
            except ValueError:pass
        coverage.set(warning)
        if warning:coverage_label.pack(fill='x')
        else:coverage_label.pack_forget()
    coverage_traces=[(variable,variable.trace_add('write',update_coverage)) for variable in (source,protocol,variables['rate'],variables['bw'],variables['offset'])]
    update_coverage()
    def config(**recorded):
        c={k:recorded[k] if k in recorded else float(v.get().replace(',','.')) for k,v in variables.items()}
        for k in ('frequency','rate','bw','sf'):c[k]=int(c[k])
        c['swap']=recorded.get('swap',bool(swap.get()))
        c['protocol']=protocol.get()
        c['lora_engine']='cpp'
        c['audio_channel']=0 if audio_channel.get()=='Lewy / mono' else 1
        c['input_kind']='audio' if source.get().startswith('Audio FM') else 'iq'
        c['multi_mode']=multi_mode.get()
        c['allow_narrow_iq']=source.get().startswith(('Malahit','Własne'))
        c['rtl_diagnostic']=bool(diagnostic_rtl.get())
        c['rtl_diagnostic_seconds']=30 if diagnostic_seconds.get().startswith('30') else 60 if diagnostic_seconds.get().startswith('1 min') else 300
        if c['multi_mode']!=MODES[0]:
            validate(c['multi_mode'],c['frequency'],c['rate'],c['offset'],c['input_kind'],allow_narrow=c['allow_narrow_iq'])
            if not 2<=c['threshold']<=40:raise ValueError('Próg: od 2 do 40 dB.')
            return c
        if c['protocol']=='aprs_afsk':
            if c['rate']<8000:raise ValueError('AFSK: próbkowanie co najmniej 8000 Hz.')
            if c['input_kind']=='iq' and (c['rate']<24000 or abs(c['offset'])+12500>=c['rate']/2):raise ValueError('FM I/Q: kanał 25 kHz musi mieścić się w paśmie wejścia.')
            if not 2<=c['threshold']<=40:raise ValueError('Próg: od 2 do 40 dB.')
            return c
        if c['input_kind']=='audio':raise ValueError('MeshCore, Meshtastic i LoRa APRS wymagają stereo I/Q. Wybierz wejście I/Q, nie audio FM.')
        if c['rate']<8000:raise ValueError('Próbkowanie musi wynosić co najmniej 8000 Hz.')
        if c['allow_narrow_iq'] and (c['rate']<c['bw']*1.2 or abs(c['offset'])+c['bw']/2>=c['rate']/2):
            preset_info.set('Malahit: próba odbioru bez blokady pasma. Dekodowanie zależy od rzeczywistego pasma I/Q; brakującej części kanału program nie odtworzy.')
        if c['sf'] not in range(7,13): raise ValueError('SF: od 7 do 12.')
        if c['bw'] not in (62500,125000,250000,500000):raise ValueError('BW: 62500, 125000, 250000 lub 500000 Hz.')
        if (c['rate'] < c['bw']*1.2 or abs(c['offset'])+c['bw']/2 >= c['rate']/2) and not c['allow_narrow_iq']:raise ValueError('Kanał nie mieści się w paśmie wejścia I/Q.')
        if not 2<=c['threshold']<=40:raise ValueError('Próg: od 2 do 40 dB.')
        return c
    def submit(z,rate,c,source,replay=False):
        state['bursts']=state.get('bursts',0)+1
        state['count']+=1
        c=dict(c,capture_received_at=time.time(),queued_monotonic=time.perf_counter())
        c['save_iq']=not replay and c.get('input_kind')=='iq' and saving.is_set() and save_next_iq.is_set()
        c['diagnostic_iq']=failed_iq_request[0] if not replay and c.get('input_kind')=='iq' and saving.is_set() and save_failed_iq.is_set() else None
        c['metrics_file']=str(session/'performance.jsonl') if saving.is_set() or c.get('rtl_diagnostic') else None
        def measure(kind):
            from rtl_trace import metric
            try:metric(c['metrics_file'],kind,capture=state['count'],duration_s=len(z)/rate,queue_size=jobs.qsize(),queue_bytes=jobs.queued_bytes(),drops=state['drops'],source=source)
            except OSError:events.put(('log','Nie udało się zapisać metryk wydajności.\n'))
        epoch=state['epoch']
        job=(state['count'],z,rate,c,source,epoch)
        try:
            jobs.put_nowait(job)
            events.put(('generation',(epoch,'mesh_queued',c['capture_received_at'])))
            if c['save_iq']:save_next_iq.clear()
            measure('queued')
            return True
        except queue.Full:
            events.put(('generation',(epoch,'mesh_dropped',c['capture_received_at'])))
            state['drops']+=1
            hint=' Wybierz jedną sieć zamiast „obie sieci”, żeby odciążyć procesor.' if c.get('multi_mode',MODES[0])!=MODES[0] else ''
            events.put(('status',f"Dekoder nie nadąża – bufor pełny (64 fragmenty / 128 MB). Pominięte fragmenty: {state['drops']}.{hint}"))
            measure('dropped')
            return False
    # Several fragments are decoded at once (one per two spare CPU cores): with a single
    # worker the multi-preset EU868 mode decoded ~1.4x slower than real time and dropped captures.
    afsk_seen=[]
    lora_seen=deque(maxlen=2048)
    seen_lock=threading.Lock();busy_lock=threading.Lock()
    def worker():
        from reception_status import native_crc_stats
        while not closing.is_set():
            try:item=jobs.get(timeout=.2)
            except queue.Empty:continue
            n,z,rate,c,source,epoch=item
            with busy_lock:state['busy']=state.get('busy',0)+1
            dequeue_at=time.perf_counter();decode_at=None;decode_wall=None;outcome='error';record_count=0
            crc_stats=(0,0,0)
            def emit(kind,value):events.put(('generation',(epoch,kind,value)))
            try:
                with tempfile.TemporaryDirectory(prefix='radiomesh-iq-') as temporary:
                    directory=Path(temporary)
                    metadata=json.dumps({'source':source,'sample_rate':rate,'config':c},indent=2)
                    (directory/'input.json').write_text(metadata,encoding='utf-8')
                    if c['save_iq']:
                        from session_iq import save_capture
                        try:
                            with save_lock:
                                if saving.is_set():
                                    save_capture(session/f'capture-{n:04d}',z,metadata)
                                    emit('log',f'Fragment {n}: zapisano I/Q do historii sesji.\n')
                        except (OSError,ValueError) as error:
                            emit('log',f'Fragment {n}: błąd zapisu I/Q: {error}\n')
                    streamed=c.get('multi_mode',MODES[0])!=MODES[0]
                    def deliver(batch):
                        for r in batch:
                            r['received_at']=c.get('capture_received_at',time.time())
                            r['receiver_tuning_hz']=round(c['frequency']+c['offset'])
                            emit('packet',(n,r))
                    decode_at=time.perf_counter()
                    if streamed:records,log=decode(z,rate,c,directory,on_records=deliver)
                    else:records,log=decode(z,rate,c,directory)
                    if 'live_sample_offset' in c:
                        filtered=[]
                        with seen_lock:
                            for r in records:
                                stamp=c['live_sample_offset']/rate+r['capture_offset_seconds']
                                key=(c.get('reception_id'),r['raw_hex'])
                                if any(other==key and abs(at-stamp)<.006 for other,at in lora_seen):
                                    continue
                                lora_seen.append((key,stamp))
                                filtered.append(r)
                        records=filtered
                    if not streamed and c['protocol']!='aprs_afsk':deliver(records)
                    crc_stats=native_crc_stats(log)
                    finished_at=time.perf_counter()
                    decode_wall=finished_at-decode_at
                    state['decode_wall']=decode_wall
                    measurements=[]
                    for path in directory.rglob('decoder.metrics.json'):
                        try:measurements.append(json.loads(path.read_text(encoding='utf-8')))
                        except (OSError,ValueError):pass
                    if measurements:health.decode_metrics(sum(m.get('cpu_s',0) for m in measurements),sum(m.get('wall_s',0) for m in measurements))
                    outcome='decoded';record_count=len(records)
                    if c.get('multi_mode',MODES[0])!=MODES[0]:emit('log',log)
                    if c['protocol']=='aprs_afsk':
                        filtered=[]
                        with seen_lock:
                            for r in records:
                                key=(c.get('reception_id'),r['raw_hex'],r['reception_offset_s'])
                                if any(a==key[0] and b==key[1] and abs(t-key[2])<.05 for a,b,t in afsk_seen):continue
                                filtered.append(r);afsk_seen.append(key)
                            afsk_seen[:]=afsk_seen[-2000:]
                        records=filtered
                        (directory/'packets.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
                    for r in records:r['received_at']=c.get('capture_received_at',time.time())
                    (directory/'packets.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
                    state['decode_latency']=(n,finished_at-c['queued_monotonic'],len(records),
                                             dequeue_at-c['queued_monotonic'],decode_wall)
                    saved=None
                    with save_lock:
                        if saving.is_set():
                            saved=session/f'capture-{n:04d}'
                            diagnostic=(not records and save_failed_iq.is_set()
                                        and c['diagnostic_iq'] is not None
                                        and c['diagnostic_iq']==failed_iq_request[0])
                            if diagnostic:
                                from session_iq import save_capture
                                try:
                                    save_capture(directory,z,metadata)
                                except (OSError,ValueError) as error:
                                    emit('log',f'Zapis diagnostyczny I/Q: {error}\n')
                                    diagnostic=False
                            shutil.copytree(directory,saved,dirs_exist_ok=c['save_iq'])
                            if diagnostic:
                                save_failed_iq.clear()
                                failed_iq_request[0]=None
                                emit('log',f'Zapisano fragment I/Q bez ramek do historii sesji: {saved.name}.\n')
                if c['protocol']=='aprs_afsk':deliver(records)
                where=f"Zapis: {saved}" if saved else 'Tylko podgląd — zapis wyłączony'
                emit('log',f"Fragment {n}: {len(records)} rekordów. {where}\n")
                emit('status',f"Fragment {n}: {len(records)} rekordów; kolejka {jobs.qsize()} ({jobs.queued_bytes()/1048576:.1f} MB); utracone {state['drops']}")
            except Exception as e:
                from diagnostics import write_error
                try:report=write_error('decoder',e,c);emit('log',f'Fragment {n}: {e}\nRaport błędu: {report}\n')
                except OSError:emit('log',f'Fragment {n}: {e}; nie udało się zapisać raportu błędu.\n')
            finally:
                queue_wait=dequeue_at-c.get('queued_monotonic',dequeue_at)
                emit('mesh_completed',(outcome,record_count,crc_stats,queue_wait,decode_wall,dequeue_at-queue_wait,c.get('capture_received_at')))
                from rtl_trace import metric
                try:metric(c.get('metrics_file'),'completed',capture=n,outcome=outcome,records=record_count,duration_s=len(z)/rate,
                           queue_wait_s=queue_wait,decode_wall_s=decode_wall if decode_wall is not None else (time.perf_counter()-decode_at if decode_at else None),
                           worker_wall_s=time.perf_counter()-dequeue_at,queue_size=jobs.qsize(),drops=state['drops'],source=source)
                except OSError:emit('log','Nie udało się zapisać metryk wydajności.\n')
                with busy_lock:state['busy']=max(0,state.get('busy',0)-1)
                jobs.task_done()
    from decoder_pool import fragment_workers
    for _ in range(fragment_workers()):threading.Thread(target=worker,daemon=True).start()
    def stop_rx():
        retuner.cancel()
        stop.set();status.set('Zatrzymywanie odbioru; zapisane fragmenty pozostają w kolejce dekodera.')
    def cancel_pending():
        count=jobs.clear_pending()
        mesh_counts['cancelled']+=count
        status.set(f'Anulowano {count} oczekujących fragmentów. Bieżący fragment dokończy się; odebrane ramki pozostają.')
    cancel_button=ttk.Button(status_row,text='Anuluj oczekujące',command=cancel_pending)
    from scanner_tuning import Tuning
    live_tuning=Tuning()
    def live(c,index):
        audio=queue.Queue(maxsize=200);gate=Gate.live(c['rate'],c)
        windows=AudioWindows(c['rate'])
        channels=(c['audio_channel']+1) if c['input_kind']=='audio' else 2
        lost=threading.Event()
        def callback(data,frames,timing,flags):
            if flags:health.gap(str(flags))
            if flags:events.put(('log','Audio: '+str(flags)+'\n'))
            try:
                audio.put_nowait((data.copy(),bool(flags) or lost.is_set()));lost.clear()
            except queue.Full:
                health.gap('Przepełnienie bufora audio')
                lost.set();events.put(('gap','Przepełnienie bufora audio — przerwa w danych.'))
        try:
            host=sd.query_hostapis(sd.query_devices(index)['hostapi'])['name']
            extra=sd.WasapiSettings(exclusive=True) if os.name=='nt' and 'WASAPI' in host else None
            sd.check_input_settings(device=index,channels=channels,dtype='float32',samplerate=c['rate'],extra_settings=extra)
            with sd.InputStream(device=index,channels=channels,samplerate=c['rate'],dtype='float32',blocksize=c['rate']//100,callback=callback,extra_settings=extra):
                events.put(('status','Odbiór działa. Odczekaj sekundę ciszy, potem wyślij wiadomość z węzła.'))
                while not stop.is_set():
                    try:a,gap=audio.get(timeout=.2)
                    except queue.Empty:continue
                    offset=live_tuning.take()
                    if offset is not None and offset!=c['offset']:
                        c=dict(c,offset=offset);gap=True
                    if gap:
                        gate=Gate.live(c['rate'],c);windows=AudioWindows(c['rate']);c['reception_id']=time.monotonic_ns()
                    z=a[:,c['audio_channel']] if c['input_kind']=='audio' else a[:,0]+1j*a[:,1]
                    health.feed(z)
                    if c['input_kind']=='audio':state['samples']=state.get('samples',0)+len(z);state['sample_at']=time.monotonic()
                    if c['input_kind']=='iq':preview(z,c['rate'],c)
                    if c['protocol']=='aprs_afsk':
                        for burst,at in windows.feed(z):submit(burst,c['rate'],dict(c,window_start_s=at),'audio AFSK live')
                        continue
                    burst,power=gate.feed(z)
                    state['noise_floor']=gate.noise
                    state['energy_active']=bool(gate.parts)
                    if burst is not None:submit(burst,c['rate'],gate.settings(c),'audio live')
                if c['protocol']=='aprs_afsk':
                    for burst,at in windows.finish():submit(burst,c['rate'],dict(c,window_start_s=at),'AFSK live — zatrzymanie')
                else:
                    burst=gate.finish()
                    if burst is not None:submit(burst,c['rate'],gate.settings(c),'audio live — zatrzymanie')
        except Exception as e:
            from diagnostics import write_error
            health.failure(e)
            try:report=write_error('audio',e,c);events.put(('log',f'Błąd wejścia: {e}\nRaport: {report}\n'))
            except OSError:events.put(('log',f'Błąd wejścia: {e}\nNie udało się zapisać raportu.\n'))
            events.put(('status','Nie udało się otworzyć wejścia. Zamknij HDSDR i sprawdź wybrane urządzenie.'))
        finally:stop.set()
    def start():
        state['last_error']=None
        if not take_tuner('main',start):return
        if state['thread'] and state['thread'].is_alive():return
        if cw_window[0] and cw_window[0].thread and cw_window[0].thread.is_alive():
            messagebox.showinfo('Odbiór','Najpierw zatrzymaj CW / RTTY / FT8 przed ponownym użyciem odbiornika.');return
        try:
            alternate_settings=None
            if alternating.get():
                from alternating_rx import Settings
                from multi_eu868 import CENTER
                if source.get()!='RTL-SDR V4 (USB)':
                    raise ValueError('Do odbioru naprzemiennego wybierz RTL-SDR V4 (USB).')
                if diagnostic_rtl.get():
                    raise ValueError('Wyłącz ciągły zapis diagnostyczny I/Q przed rozpoczęciem odbioru naprzemiennego.')
                alternate_settings=Settings.parse(alternating_frequency.get(),alternating_mode.get(),
                                                  mesh_seconds.get(),other_seconds.get())
                if alternate_settings.timed:
                    from ft8_mode import executable
                    if not executable().is_file():
                        raise ValueError('Brak dekodera FT8 / FT4. Sprawdź instalację dekodera.')
                if multi_mode.get()!=MODES[3]:
                    multi_mode.set(MODES[3])
                    multi_changed(clear=False)
                variables['frequency'].set(str(CENTER))
            rtl=source.get().startswith(('RTL','SDRplay'))
            if rtl:
                variables['rate'].set(str(500000 if multi_mode.get()!=MODES[0] else (250000 if protocol.get()=='aprs_afsk' else rtl_rate(int(variables['bw'].get())))))
                if multi_mode.get()==MODES[0]:
                    variables['frequency'].set(str(round(float(variables['frequency'].get())+float(variables['offset'].get()))))
                variables['offset'].set('0')
            c=config()
            live_tuning.clear()
            c.update(source=source.get(),**rsp.config())
            health.reset()
            state.update(samples=0,sample_at=0,bursts=0,noise_floor=None,energy_active=False)
            state['receiver_source']=source.get()
            c['reception_id']=time.monotonic_ns()
            state['protocol']=c['protocol']
            state['multi_mode']=c['multi_mode']
            if rtl:
                if c['protocol']=='aprs_afsk':c['bw']=62500
                if auto_gain.get() and c['source'].startswith('RTL'):
                    # Tuner AGC (0) reacts to every burst; auto gain needs a fixed starting value.
                    try:start_gain=float(rtlvars['gain'].get())
                    except ValueError:start_gain=0
                    if start_gain<=0:rtlvars['gain'].set('20.7')
                c.update({k:float(v.get()) for k,v in rtlvars.items()})
                c['biastee']=biastee.get()
                c['rtl_index']=int(c['rtl_index']);c['ppm']=int(c['ppm'])
                if c['rtl_index']<0 or not (1000 if c['source'].startswith('SDRplay') else 24000000)<=c['frequency']<=(2000000000 if c['source'].startswith('SDRplay') else 1766000000):raise ValueError('Sprawdź indeks RTL i częstotliwość.')
                state['receiver_config']=dict(c)
                state['alternating_phase']=None
                if alternate_settings is not None:
                    if str(alternating_page) not in tabs.tabs():
                        tabs.add(alternating_page,text='Drugie pasmo')
                    append_alternating_text(f'\n{alternate_settings.frequency/1e6:.6f} MHz · {alternate_settings.mode}\n')
                stop.clear()
                state['thread']=threading.Thread(target=live_rtl,args=(c,alternate_settings),daemon=True)
                state['thread'].start()
                return
            if device.current()<0:raise ValueError('Wybierz wejście I/Q.')
            index=ids[device.current()]
            state['receiver_config']=dict(c)
        except Exception as e:messagebox.showerror('Ustawienia',str(e));return
        stop.clear();state['thread']=threading.Thread(target=live,args=(c,index),daemon=True);state['thread'].start()
    def live_rtl(c,alternate_settings=None):
        from rtl_input import receive
        if c.get('rtl_diagnostic') and not c.get('source','').startswith('SDRplay'):
            c=dict(c,rtl_trace_folder=str(session/f'rtl-diagnostic-{time.time_ns()}'))
        rate=500000 if c.get('multi_mode',MODES[0])!=MODES[0] else rtl_rate(c['bw']);gate=Gate.live(rate,c);started=False
        windows=AudioWindows(rate)
        def block(z):
            nonlocal started,c,gate,windows
            offset=live_tuning.take()
            if offset is not None and offset!=c['offset']:
                c=dict(c,offset=offset,reception_id=time.monotonic_ns())
                gate=Gate.live(rate,c);windows=AudioWindows(rate)
            preview(z,rate,c)
            if not started:
                events.put(('status',c.get('source','RTL-SDR')+' odbiera. Odczekaj sekundę ciszy i wyślij wiadomość.'));started=True
            if c['protocol']=='aprs_afsk':
                for burst,at in windows.feed(z):submit(burst,rate,dict(c,window_start_s=at),'RTL-SDR FM AFSK')
                return
            burst,_=gate.feed(z)
            state['noise_floor']=gate.noise
            state['energy_active']=bool(gate.parts)
            if burst is not None:submit(burst,rate,gate.settings(c),'RTL-SDR V4 USB')
        def flush():
            if c['protocol']!='aprs_afsk':
                burst=gate.finish()
                label='RTL-SDR — koniec nasłuchu pasma' if alternate_settings is not None else 'RTL-SDR — zatrzymanie'
                if burst is not None:submit(burst,rate,gate.settings(c),label)
            else:
                for burst,at in windows.finish():submit(burst,rate,dict(c,window_start_s=at),'RTL-SDR FM AFSK — zatrzymanie')
        def mesh_slot():
            nonlocal gate,c
            c=dict(c,reception_id=time.monotonic_ns())
            gate=Gate.live(rate,c)
            state.update(noise_floor=None,energy_active=False)
            return block,flush
        def other_preview(z,other_rate,tuner,bandwidth):
            health.feed(z)
            preview(z,other_rate,dict(c,frequency=tuner['frequency'],
                                      offset=alternate_settings.frequency-tuner['frequency'],
                                      bw=bandwidth or 0,swap=False,protocol=alternate_settings.mode))
        def phase(frequency,mode):
            state['alternating_phase']=(frequency,mode)
            state.update(noise_floor=None,energy_active=False)
            label=f'{frequency/1e6:.6f} MHz · {mode}' if mode else 'EU868 · MeshCore + Meshtastic'
            events.put(('status','Odbiór naprzemienny · '+label))
        try:
            if alternate_settings is not None:
                from alternating_rx import receive as receive_alternating
                started=True
                receive_alternating(c,alternate_settings,stop,mesh_slot,other_preview,phase,
                                    lambda text:events.put(('alternating_text',text)),
                                    lambda line:events.put(('log',line+'\n')),health.feed)
            elif c.get('source','').startswith('SDRplay'):
                from sdrplay_input import stream
                def rsp_block(z):health.feed(z);block(z)
                stream(dict(c,rate=rate,index=c['rtl_index']),stop,rsp_block,lambda line:events.put(('log',line)))
            else:receive(c,stop,block,lambda line:events.put(('log',line)),on_quality=lambda raw:health.feed(raw,raw_u8=True))
            if alternate_settings is None:flush()
        except Exception as e:
            from diagnostics import write_error
            health.failure(e)
            try:report=write_error('rtl',e,c);events.put(('log',str(e)+f'\nRaport błędu: {report}\n'))
            except OSError:events.put(('log',str(e)+'\nNie udało się zapisać raportu błędu.\n'))
            state['last_error']=(c.get('source','RTL-SDR'),str(e))
            events.put(('status','Błąd '+c.get('source','RTL-SDR')+' — szczegóły w logu poniżej.'))
        finally:
            state['alternating_phase']=None
            stop.set()
    def open_wav():
        if state['thread'] and state['thread'].is_alive():messagebox.showinfo('Odbiór','Najpierw zatrzymaj bieżący odbiór.');return
        try:
            c=config();c['reception_id']=time.monotonic_ns()
        except Exception as e:messagebox.showerror('Ustawienia',str(e));return
        path=filedialog.askopenfilename(filetypes=[('Nagranie WAV PCM16 (AFSK: audio FM lub I/Q wg źródła)','*.wav')])
        if not path:return
        state['receiver_config']=dict(c);state['receiver_source']='Nagranie WAV'
        state['protocol']=c['protocol']
        health.reset()
        def run():
            try:
                if c['protocol']=='aprs_afsk' and c['input_kind']=='audio':z,rate=read_audio_wav(path,c['audio_channel'])
                else:z,rate=read_wav(path)
                if c.get('multi_mode',MODES[0])!=MODES[0]:validate(c['multi_mode'],c['frequency'],rate,c['offset'],c['input_kind'],allow_narrow=c.get('allow_narrow_iq',False))
                if c['protocol']=='aprs_afsk':
                    if c['input_kind']=='iq' and (rate<24000 or abs(c['offset'])+12500>=rate/2):raise ValueError('Kanał FM poza pasmem pliku I/Q.')
                    windows=AudioWindows(rate)
                    for pos in range(0,len(z),rate):
                        if stop.is_set():return
                        block=z[pos:pos+rate]
                        health.feed(block)
                        for burst,at in windows.feed(block):
                            while jobs.full(burst.nbytes) and not stop.is_set():time.sleep(.1)
                            if not stop.is_set():submit(burst,rate,dict(c,window_start_s=at),path)
                    for burst,at in windows.finish():
                        while jobs.full(burst.nbytes) and not stop.is_set():time.sleep(.1)
                        if not stop.is_set():submit(burst,rate,dict(c,window_start_s=at),path)
                    return
                if abs(c['offset'])+c['bw']/2>=rate/2 and not c.get('allow_narrow_iq',False):raise ValueError('Kanał poza pasmem pliku.')
                gate=Gate(rate,c['threshold']);step=rate//100
                for pos in range(0,len(z),step):
                    if stop.is_set():break
                    block=z[pos:pos+step]
                    health.feed(block)
                    burst,_=gate.feed(block)
                    if burst is not None:
                        while jobs.full(burst.nbytes) and not stop.is_set():time.sleep(.1)
                        if not stop.is_set():submit(burst,rate,c,f'{path} @ {pos/rate:.2f}s')
                burst=gate.finish()
                if burst is not None and not stop.is_set():
                    while jobs.full(burst.nbytes) and not stop.is_set():time.sleep(.1)
                    if not stop.is_set():submit(burst,rate,c,path+' koniec')
            except Exception as e:
                from diagnostics import write_error
                try:report=write_error('wav',e,c);events.put(('log',f'{e}\nRaport: {report}\n'))
                except OSError:events.put(('log',f'{e}\nNie udało się zapisać raportu.\n'))
            finally:stop.set()
        stop.clear();state['thread']=threading.Thread(target=run,daemon=True);state['thread'].start()
    ttk.Button(buttons,text='Otwórz WAV',command=open_wav).pack(side='left')
    keybutton=ttk.Button(buttons,text='Klucze kanałów',command=lambda:keys.dialog(app));keybutton.pack(side='left',padx=6)
    def edit_regions():
        from tkinter import simpledialog
        from meshcore_region import configured_names,save_names,catalog_names
        value=simpledialog.askstring('Nazwy regionów MeshCore',f'Katalog automatyczny: {len(catalog_names())} nazw. Dodatkowe nazwy scope oddziel przecinkami.\nWielkość liter ma znaczenie. Nazwa kanału i region mogą być różne.',initialvalue=', '.join(configured_names()),parent=app)
        if value is None:return
        try:save_names([n.strip() for n in value.split(',') if n.strip()])
        except OSError as exc:messagebox.showerror('Regiony',str(exc));return
        for row,r in frame_records.items():tree.set(row,'region',region_label(r))
        chat_dirty.update((id(item),item) for item in messages.items.values())
        render_chat()
    ttk.Button(buttons,text='Regiony',command=edit_regions).pack(side='left',padx=6)
    import aprs_is
    aprs_gate=aprs_is.Gate()
    ttk.Button(buttons,text='APRS-IS / aprs.fi',command=lambda:aprs_is.dialog(app,aprs_gate)).pack(side='left',padx=6)
    ttk.Button(buttons,text='Wyczyść ekran',command=lambda:clear_screen()).pack(side='left',padx=6)
    scanner_windows={}
    sstv_window=[None]
    radiosonde_window=[None]
    broadcast_window=[None]
    def receiver_available(kind):
        windows=[*scanner_windows.items(),('cw',cw_window[0]),('aviation',aviation_window[0]),
                 ('radiosonde',radiosonde_window[0]),('broadcast',broadcast_window[0])]
        sstv=sstv_window[0]
        if kind!='sstv' and sstv and sstv.rf_live and sstv.thread and sstv.thread.is_alive():
            return False
        if kind!='main' and state['thread'] and state['thread'].is_alive():return False
        return not any(name!=kind and holds_tuner(win) for name,win in windows)
    def holds_tuner(win):
        """Running and using the receiver (UX53-r43: internet aircraft data does not)."""
        return bool(win and not getattr(win,'closed',False) and win.thread and win.thread.is_alive()
                    and getattr(win,'uses_tuner',lambda:True)())
    view_hosts={};mesh_packing={}
    view_titles={'mesh':app.title()}
    def show_view(key):
        """Show one view in the main window: 'mesh' (Sieci / APRS), 'radio' or 'aviation'."""
        host=view_hosts.get(key)
        if key!='mesh' and (host is None or not host.winfo_exists()):return
        if key==current_view[0]:mark_nav(key);return
        if current_view[0]=='mesh':
            if view_expanded[0]:expand_map(False)
            for widget in (quickbar,dock.body):
                if widget.winfo_manager():
                    info=widget.pack_info();info.pop('in',None);mesh_packing[str(widget)]=info;widget.pack_forget()
        else:
            old=view_hosts.get(current_view[0])
            if old is not None and old.winfo_exists():old.pack_forget()
        if key=='mesh':
            previous=navigation
            for widget in (quickbar,dock.body):
                widget.pack(**dict(mesh_packing.get(str(widget),{'fill':'x'}),after=previous));previous=widget
            app.title(view_titles['mesh'])
        else:
            host.pack(fill='both',expand=True,after=navigation)
            app.title(host.title() or view_titles['mesh'])
        current_view[0]=key;mark_nav(key)
    chrome_packing={}
    def view_fullscreen(value):
        """Full view of Radio / Lotnictwo: hide the main header and the view buttons too."""
        for widget in (header,navigation):
            if value and widget.winfo_manager():
                info=widget.pack_info();info.pop('in',None);chrome_packing[str(widget)]=info;widget.pack_forget()
        if not value:
            first=frame.pack_slaves()[0] if frame.pack_slaves() else None
            for widget in (header,navigation):
                if not widget.winfo_manager() and str(widget) in chrome_packing:
                    options=dict(chrome_packing[str(widget)])
                    if first is not None and first is not widget:options['before']=first
                    widget.pack(**options)
                    first=None
            # header first, navigation right after it
            if navigation.winfo_manager() and header.winfo_manager():navigation.pack_configure(after=header)
    def stop_window(window):
        if hasattr(window,'stop_scan'):window.stop_scan()
        elif hasattr(window,'retuner'):window.retuner.cancel();window.stop.set()
        elif hasattr(window,'stop'):window.stop.set()
    def tuner_users():
        users=[]
        if state['thread'] and state['thread'].is_alive():users.append('Sieci / APRS')
        names={'Radio':'Radio',None:'Skaner','KF':'Nasłuch KF','VHF':'Nasłuch VHF','UHF':'Nasłuch UHF'}
        others=[*((names.get(name,f'Nasłuch {name}'),win) for name,win in scanner_windows.items()),
                ('Lotnictwo',aviation_window[0]),('Dekodery',cw_window[0]),('Radiosondy',radiosonde_window[0]),
                ('Radio FM · DAB+',broadcast_window[0])]
        for label,win in others:
            if holds_tuner(win):users.append(label)
        sstv=sstv_window[0]
        if sstv and not sstv.closed and sstv.rf_live and sstv.thread and sstv.thread.is_alive():users.append('SSTV')
        return users
    def stop_all():
        if state['thread'] and state['thread'].is_alive() and not stop.is_set():stop_rx()
        for win in [*scanner_windows.values(),aviation_window[0],cw_window[0],radiosonde_window[0],sstv_window[0],broadcast_window[0]]:
            if win and not win.closed and win.thread and win.thread.is_alive():stop_window(win)
    def view_pulse():
        key=current_view[0]
        if key=='mesh':return None
        if key=='broadcast':
            hold=broadcast_window[0]
            view=hold.view if hold else None
            if view and view.current and view.playing():return 'ok',f"Radio FM · DAB+ · gra: {view.current['label']}"
            return 'idle','Radio FM · DAB+ · wybierz stację'
        window=scanner_windows.get('Radio') if key=='radio' else aviation_window[0]
        if window is None or window.closed:return None
        name={'radio':'Radio','aviation':'Lotnictwo'}.get(key,key)
        try:detail=(window.status.get() or '').strip().splitlines()[0]
        except (AttributeError,IndexError,tk.TclError):detail=''
        # One short sentence: the full status stays in the view itself.
        for mark in ('. ',' · ',' – ',' — ',': '):detail=detail.split(mark)[0]
        detail=detail.rstrip('.')
        if len(detail)>32:detail=detail[:31].rstrip()+'…'
        if window.thread and window.thread.is_alive():
            return 'ok',f'{name} · odbiór działa'+(f' · {detail}' if detail else '')
        if key=='radio' and state['thread'] and state['thread'].is_alive():
            return 'ok',f'{name} · dekodowanie sieci działa – ramki w panelu „Wynik”'
        return 'idle',f'{name} · '+(detail or 'gotowy')
    def take_tuner(kind,retry):
        """Start in one view stops the reception of another (one tuner) and starts again."""
        if receiver_available(kind):return True
        if kind!='main' and state['thread'] and state['thread'].is_alive() and not stop.is_set():stop_rx()
        for name,win in [*scanner_windows.items(),('cw',cw_window[0]),('aviation',aviation_window[0]),('radiosonde',radiosonde_window[0]),('broadcast',broadcast_window[0])]:
            if name!=kind and holds_tuner(win):stop_window(win)
        deadline=time.monotonic()+8
        def wait():
            if receiver_available(kind):retry();return
            if time.monotonic()<deadline:app.after(100,wait)
            else:messagebox.showinfo('Odbiornik','Nie udało się zwolnić odbiornika w innym widoku. Naciśnij tam Stop i spróbuj ponownie.')
        app.after(100,wait)
        return False
    def open_scanner(profile=None,show=True):
        from hf_scan_ui import Window
        window=scanner_windows.get(profile)
        if window and not window.closed:
            if profile=='Radio':
                if show:show_view('radio')
            else:window.w.deiconify();window.w.lift();window.w.focus_force()
            return window
        host=None
        if profile=='Radio':
            from embedded_view import Host
            host=Host(frame);view_hosts['radio']=host;host.on_fullscreen=view_fullscreen
        window=Window(app,lambda:receiver_available(profile),transfer_hf_decoder,profile,host=host)
        if profile=='Radio':
            window.available=lambda:take_tuner('Radio',window.radio_start)
        window.on_mesh=mesh_from_radio
        window.on_mesh_stop=lambda:stop_rx()
        window.on_mesh_show=lambda:(show_view('mesh'),tabs.select(chatpage))
        window.mesh_running=lambda:bool(state['thread'] and state['thread'].is_alive() and not stop.is_set())
        window.mesh_reason=lambda:headline.get()
        scanner_windows[profile]=window
        if profile=='Radio' and show:show_view('radio')
        return window
    def mesh_from_radio(kind):
        """Radio window → mesh / APRS decoding, which runs in this window: stop the other
        reception, set the protocol and its preset, show the conversation and start."""
        targets={'meshcore':('meshcore',MODES[3],None),'meshtastic':('meshtastic',MODES[2],None),'meshcom':('meshcom',None,None),
                 'lora_aprs':('lora_aprs',None,None),'aprs_afsk':('aprs_afsk',None,None)}
        if kind not in targets:return
        radio=scanner_windows.get('Radio')
        def started():
            if radio and not radio.closed and state['thread'] and state['thread'].is_alive():
                # Stay in the Radio window: its "Wynik" panel shows the frames as they come.
                radio.mesh_started({'meshcore':'MeshCore + Meshtastic EU868','meshtastic':'Meshtastic EU868','meshcom':'MeshCom 433.175',
                                    'lora_aprs':'LoRa APRS 433.775','aprs_afsk':'APRS 144.800'}[kind])
                show_view('radio')
            else:show_view('mesh')
        run_network(*targets[kind],usb=True,on_started=started)
    def run_network(proto,mode=None,title=None,*,usb=False,on_started=None):
        """Stop any reception on the tuner, set protocol + mode or preset (by title) and start."""
        radio=scanner_windows.get('Radio')
        if radio and not radio.closed and radio.thread and radio.thread.is_alive():radio.stop_rx()
        if state['thread'] and state['thread'].is_alive() and not stop.is_set():stop_rx()
        deadline=time.monotonic()+8
        def go():
            busy=bool((radio and radio.thread and radio.thread.is_alive()) or (state['thread'] and state['thread'].is_alive()))
            if busy:
                if time.monotonic()<deadline:app.after(80,go)
                else:messagebox.showinfo('Sieci mesh','Nie zatrzymano poprzedniego odbioru. Naciśnij Stop i spróbuj ponownie.')
                return
            if usb and not source.get().startswith(('RTL','SDRplay')):source.set('RTL-SDR V4 (USB)');source_changed(clear=False)
            if source.get().startswith('Audio FM') and proto!='aprs_afsk':
                status.set('Wejście „Audio FM” obsługuje tylko APRS AFSK. Dla LoRa wybierz RTL-SDR, SDRplay albo stereo I/Q.');return
            alternating.set(False)
            protocol.set(proto);change_protocol(clear=False)
            if mode:multi_mode.set(mode);multi_changed(clear=False)
            else:
                titles=[p['title'] for p in active_presets]
                index=titles.index(title) if title in titles else 0
                if active_presets:preset.current(index+1);apply_preset()
            tabs.select(chatpage)
            start()
            if on_started:on_started()
        go()
    def open_radiosondes():
        from radiosonde_ui import Window
        window=radiosonde_window[0]
        if window and not window.closed:
            window.w.lift()
            return
        if window and window.thread and window.thread.is_alive():
            return
        radiosonde_window[0]=Window(app,lambda row:open_scanner('UHF').use_reference(row),
                                    lambda:open_scanner('Radiosondy'),
                                    lambda:receiver_available('radiosonde'))
    def open_sstv():
        from sstv_ui import Window
        window=sstv_window[0]
        if window and not window.closed:
            window.w.lift()
            return
        if window and window.rf_live and window.thread and window.thread.is_alive():
            return
        sstv_window[0]=Window(app,lambda:receiver_available('sstv'),session)
    aviation_window=[None]
    def open_aviation():
        from aviation_ui import Window
        if aviation_window[0] and not aviation_window[0].closed:
            show_view('aviation');return
        from embedded_view import Host
        host=Host(frame);view_hosts['aviation']=host;host.on_fullscreen=view_fullscreen
        window=aviation_window[0]=Window(app,session,lambda:open_scanner('AM lotnicze'),host=host)
        # Start in Lotnictwo takes the tuner from another view (it used to refuse to open).
        window.receiver_available=lambda:take_tuner('aviation',window.start)
        show_view('aviation')
    class BroadcastHold:
        """Radio FM · DAB+ in the tuner sharing: DAB+ and its scan hold the tuner (FM runs in Radio)."""
        closed=False
        def __init__(self,view):self.view=view
        @property
        def thread(self):return self if self.view.active() else None
        def is_alive(self):return self.view.active()
        def stop_scan(self):self.view.release()
        def close(self):self.closed=True;self.view.release()
    class BroadcastEngine:
        """What the Radio FM · DAB+ view needs from the main window (UX53-r40)."""
        def radio(self,create=False):
            window=scanner_windows.get('Radio')
            if (window is None or window.closed) and create:window=open_scanner('Radio',show=False)
            return window if window and not window.closed else None
        def play_fm(self,row):
            radio=self.radio(True)
            if radio.dab_active():radio.dab_panel.stop()
            if take_tuner('Radio',lambda:radio.use_reference(row)):radio.use_reference(row)
        def stop_fm(self):
            radio=self.radio()
            if radio and radio.thread and radio.thread.is_alive():radio.stop_rx()
        def fm_state(self):
            radio=self.radio()
            if radio is None:return None
            try:hz=float(radio.dial.get())
            except (ValueError,tk.TclError):hz=0
            playing=bool(radio.thread and radio.thread.is_alive() and not radio.stop.is_set() and radio.mode.get()=='WFM')
            clean=lambda value:value.split(': ',1)[-1].strip().strip('—').strip()
            return dict(playing=playing,hz=hz,rds_name=clean(radio.rds_name.get()),rds_text=clean(radio.rds_text.get()),
                        level=radio.audio_status.get())
        def free_tuner(self,then):
            radio=self.radio()
            if radio and radio.dab_active():radio.dab_panel.stop()
            if take_tuner('broadcast',then):then()
        def receiver(self):
            radio=self.radio()
            if radio is None:return dict(gain=None,ppm=0,index=0,device=None)
            def number(key):
                try:return float(radio.vars[key].get())
                except (KeyError,ValueError,tk.TclError):return 0
            return dict(gain=number('gain') or None,ppm=int(number('ppm')),index=int(number('index')),
                        device=radio.output_devices.get(radio.output.get()))
        def set_volume(self,value):
            radio=self.radio()
            if radio:radio.volume.set(value)
    def open_broadcast():
        """Radio FM · DAB+ (UX53-r40): its own view for broadcast radio."""
        if broadcast_window[0] is not None:show_view('broadcast');return broadcast_window[0].view
        from embedded_view import Host
        import broadcast_ui
        host=Host(frame);view_hosts['broadcast']=host;host.title('RadioMesh IQ — Radio FM · DAB+')
        view=broadcast_ui.View(host,BroadcastEngine());view.pack(fill='both',expand=True)
        broadcast_window[0]=BroadcastHold(view)
        show_view('broadcast')
        return view
    cw_window=[None]
    def open_cw():
        from cw_ui import Window
        if cw_window[0] and not cw_window[0].closed:
            cw_window[0].w.lift();return cw_window[0]
        if state['thread'] and state['thread'].is_alive():
            messagebox.showinfo('CW','Zatrzymaj bieżący odbiór przed użyciem tego samego odbiornika w oknie CW.');return
        if aviation_window[0] and aviation_window[0].thread and aviation_window[0].thread.is_alive():
            messagebox.showinfo('CW','Najpierw zatrzymaj odbiór w oknie lotnictwa.');return
        cw_window[0]=Window(app,session)
        cw_window[0].receiver_available=lambda:receiver_available('cw')
        return cw_window[0]
    def transfer_hf_decoder(mode,dial,radio):
        if not receiver_available('cw'):return False
        window=open_cw()
        if window is None:return False
        window.retuner.cancel()
        from hf_modes import decoder_settings
        from hf_scan import RANGES
        cfg=decoder_settings(mode,dial,radio.get('center') if radio.get('source','').startswith(('RTL','SDRplay')) else None)
        for band,(low,high) in RANGES.items():
            if low<=dial<=high:window.band.set(band);break
        window.mode.set(cfg.pop('mode'));window.mode_changed()
        window.source.set(radio.get('source','RTL-SDR V4 USB'))
        for key in window.rsp.vars:
            if key in radio:window.rsp.vars[key].set(radio[key])
        for key,value in cfg.items():window.vars[key].set(str(value))
        for key in ('index','ppm'):window.vars[key].set(str(radio[key]))
        rate,gain=window.usb_parameters()
        gain.set(str(radio['gain']))
        if radio.get('source','').startswith('Malahit'):
            window.vars['frequency'].set(str(radio['center']));window.vars['rate'].set(str(radio['rate']));window.vars['offset'].set(str(dial-radio['center']))
            if radio.get('device') in window.ids:window.device.current(window.ids.index(radio['device']))
        window.biastee.set(bool(radio.get('biastee',False)));window.swap.set(bool(radio.get('swap',False)))
        window.apply_station_parameters(radio.get('station',{}))
        window.wide_preview.set(True);rate.set(str(radio.get('capture_rate',1000000)))
        window.show_mode_controls();window.update_hint()
        window.listening.set(f'Ustawiono: {dial/1e6:.6f} MHz')
        window.status.set('Ustawienia ze skanera. Naciśnij Start odbioru.')
        window.w.deiconify()
        window.w.lift()
        window.w.focus_force()
        if radio.get('start_live'):
            window.status.set(f'Uruchamianie odbioru ze skanera · {dial/1e6:.6f} MHz…')
            return window.start()
        return True
    savebar=ttk.Frame(frame);savebar.pack(fill='x',pady=5)
    save_actions=ttk.Frame(savebar);save_actions.pack(fill='x')
    session_tools=ttk.Frame(savebar);session_tools.pack(fill='x',pady=4)
    save_status=tk.StringVar(value='Zapis WŁĄCZONY — ramki, ustawienia i logi')
    def toggle_save(enabled):
        with save_lock:
            if enabled:saving.set()
            else:saving.clear()
            if not enabled:
                save_next_iq.clear()
                save_failed_iq.clear()
                failed_iq_request[0]=None
        save_status.set('Zapis WŁĄCZONY — ramki, ustawienia i logi' if enabled else 'Zapis WYŁĄCZONY — odbiór i czat nadal działają')
        save_badge.set('Zapis sesji: włączony' if enabled else 'Zapis sesji: wyłączony')
        on_button.configure(state='disabled' if enabled else 'normal')
        off_button.configure(state='normal' if enabled else 'disabled')
    on_button=ttk.Button(save_actions,text='Włącz zapis',command=lambda:toggle_save(True),state='disabled');on_button.pack(side='left')
    off_button=ttk.Button(save_actions,text='Wyłącz zapis',command=lambda:toggle_save(False));off_button.pack(side='left',padx=6)
    def open_results():
        if os.name=='nt':os.startfile(str(session))
        else:
            command='open' if sys.platform=='darwin' else 'xdg-open'
            try:subprocess.Popen([command,str(session)])
            except OSError:messagebox.showinfo('Folder wyników',str(session))
    ttk.Button(session_tools,text='Otwórz folder zapisów',command=open_results).pack(side='left',padx=6)
    def arm_iq():
        if not saving.is_set():
            messagebox.showinfo('Zapis I/Q','Najpierw włącz zapis sesji.',parent=app)
        elif save_next_iq.is_set():
            save_next_iq.clear()
        else:
            save_next_iq.set()
    iq_button=ttk.Button(session_tools,text='Zapisz następny fragment I/Q',command=arm_iq)
    iq_button.pack(side='left',padx=4)
    def open_errors():
        from diagnostics import error_directory
        folder=error_directory();folder.mkdir(parents=True,exist_ok=True)
        if os.name=='nt':os.startfile(str(folder))
        else:
            try:subprocess.Popen(['open' if sys.platform=='darwin' else 'xdg-open',str(folder)])
            except OSError:messagebox.showinfo('Logi błędów',str(folder))
    ttk.Button(session_tools,text='Logi błędów',command=open_errors).pack(side='left',padx=6)
    ttk.Label(save_actions,textvariable=save_status).pack(side='left',padx=8)
    tabs=ttk.Notebook(frame);tabs.pack(fill='both',expand=True,pady=8)
    alternating_page=ttk.Frame(tabs,padding=8)
    alternating_status=tk.StringVar(value='Odbiór zatrzymany')
    ttk.Label(alternating_page,textvariable=alternating_status).pack(anchor='w',pady=(0,6))
    alternating_scroll=ttk.Scrollbar(alternating_page,orient='vertical')
    alternating_scroll.pack(side='right',fill='y')
    alternating_text=tk.Text(alternating_page,wrap='word',state='disabled',height=8,
                             yscrollcommand=alternating_scroll.set)
    alternating_scroll.configure(command=alternating_text.yview)
    alternating_text.pack(side='left',fill='both',expand=True)
    def append_alternating_text(text):
        alternating_text.configure(state='normal')
        alternating_text.insert('end',text)
        lines=int(alternating_text.index('end-1c').split('.')[0])
        if lines>2000:alternating_text.delete('1.0',f'{lines-1999}.0')
        alternating_text.see('end')
        alternating_text.configure(state='disabled')
    radio_fold=Fold([controls],status_label)
    tools_fold=Fold([buttons,savebar],tabs);tools_fold.hide()
    chatpage=ttk.Frame(tabs);rawpage=ttk.Frame(tabs)
    tabs.add(chatpage,text='Rozmowa');tabs.add(rawpage,text='Wszystkie ramki (0)')
    scope_page=ttk.Frame(tabs);tabs.add(scope_page,text='Widmo i wodospad')
    from spectrum import Spectrum
    scope=Spectrum(tabs,fast_waterfall=True,compact_options=True,monitor=health)
    from click_tuning import Retune
    retuner=Retune(app,lambda:state['thread'],stop,start,status.set)
    def tune_scope(hz):
        if multi_mode.get()!=MODES[0]:status.set('Strojenie kliknięciem: wybierz Pojedynczy preset.');return
        if source.get().startswith('Audio FM'):status.set('Wejście audio FM: częstotliwość ustaw na radiu.');return
        active=state.get('receiver_config',{})
        if (state['thread'] and state['thread'].is_alive() and not stop.is_set()
                and state.get('receiver_source')==source.get() and active.get('protocol')==protocol.get()
                and active.get('multi_mode')==MODES[0]):
            displayed_center=scope.latest[2]['frequency'] if scope.latest else float(variables['frequency'].get())
            offset=round(displayed_center+hz-active['frequency'])
            width=25000 if active['protocol']=='aprs_afsk' else active['bw']
            limit=active['rate']*(.35 if source.get().startswith('RTL') else .45)
            if abs(offset)+width/2<=limit:
                variables['offset'].set(str(offset))
                live_tuning.request(offset)
                status.set(f"Nasłuch: {(active['frequency']+offset)/1e6:.6f} MHz")
                return
            if not source.get().startswith(('RTL','SDRplay')):
                status.set('Poza dostępnym pasmem I/Q. Przestrój odbiornik zewnętrzny.')
                return False
        if source.get().startswith(('RTL','SDRplay')):
            center=scope.latest[2]['frequency'] if scope.latest else float(variables['frequency'].get())
            variables['frequency'].set(str(round(center+hz)));variables['offset'].set('0')
            label=f'RF {(center+hz)/1e6:.6f} MHz'
        else:variables['offset'].set(str(round(hz)));label=f'Przesunięcie I/Q {hz:.0f} Hz'
        retuner.apply(label)
    scope.on_tune=tune_scope
    from frequency_controls import Bar
    def set_scope_frequency(hz):
        if not (1000 if source.get().startswith('SDRplay') else 500000)<=hz<=1766000000:raise ValueError('Częstotliwość poza zakresem odbiornika.')
        center=scope.latest[2]['frequency'] if scope.latest else float(variables['frequency'].get())
        return tune_scope(hz-center)
    frequency_bar=Bar(scope,lambda:float(variables['frequency'].get())+float(variables['offset'].get()),set_scope_frequency,status.set,[variables['frequency'],variables['offset']])
    frequency_bar.pack(fill='x',before=scope.controls);frequency_bar.attach(scope)
    def planned_scope(*args):
        if scope.latest is None:
            try:scope.nominal=(float(variables['frequency'].get()),float(variables['rate'].get()))
            except ValueError:return
            scope.draw()
    for variable in (variables['frequency'],variables['rate']):variable.trace_add('write',planned_scope)
    planned_scope()

    from route_panel import Panel
    route_window=tk.Toplevel(app);route_window.title('Trasa wybranej ramki');route_window.geometry('1100x600');route_window.withdraw()
    route_panel=Panel(route_window);route_panel.pack(fill='both',expand=True)
    route_window.protocol('WM_DELETE_WINDOW',route_window.withdraw)
    from live_network import Panel as LiveNetwork
    live_network=LiveNetwork(tabs);tabs.add(live_network,text='Mapa sieci Live')
    inline_scope_open=tk.BooleanVar(app,value=False)
    inline_scope_label=tk.StringVar(app,value='Rozwiń widmo i wodospad ▾')
    frame_scope_heights={'Niski':(110,160),'Średni':(165,130),'Wysoki':(230,105)}
    frame_scope_size=tk.StringVar(app,value='Niski')
    inline_scope_hosts={}
    def add_inline_scope(page,before=None):
        panel=ttk.Frame(page)
        panel.pack(fill='x',before=before,pady=(2,6))
        bar=ttk.Frame(panel)
        bar.pack(fill='x')
        ttk.Button(bar,textvariable=inline_scope_label,style='MainStart.TButton',
                   command=lambda:inline_scope_open.set(not inline_scope_open.get())).pack(side='left')
        body=ttk.Frame(panel)
        full_button=ttk.Button(bar,text='Otwórz kartę widma',command=lambda:tabs.select(scope_page))
        size=ttk.Frame(bar)
        ttk.Label(size,text='Wysokość podglądu:').pack(side='left',padx=(4,6))
        page_size=frame_scope_size if page is rawpage else tk.StringVar(
            app,value='Niski' if page is live_network else 'Średni')
        ttk.Combobox(size,textvariable=page_size,values=tuple(frame_scope_heights),
                     state='readonly',width=8).pack(side='left')
        page_size.trace_add('write',lambda *_:resize_inline_scope())
        inline_scope_sizes[str(page)]=page_size
        inline_scope_hosts[str(page)]=(body,full_button,size)
    inline_scope_sizes={}
    add_inline_scope(chatpage)
    add_inline_scope(rawpage)
    add_inline_scope(live_network,before=live_network.canvas)

    def inline_scope_height():
        selected=tabs.select()
        choice=inline_scope_sizes[selected].get()
        height,reserve=frame_scope_heights.get(choice,frame_scope_heights['Średni'])
        body,_,_=inline_scope_hosts[selected]
        panel=body.master
        page=panel.master
        if page is not rawpage and choice!='Wysoki':
            reserve=max(150,reserve)
        occupied=0
        for widget in page.pack_slaves():
            info=widget.pack_info()
            if widget is panel or info['expand'] or info['side'] not in ('top','bottom'):continue
            padding=info['pady']
            if not isinstance(padding,tuple):padding=(padding,)
            occupied+=widget.winfo_reqheight()+sum(map(int,padding))*(2 if len(padding)==1 else 1)
        controls=scope.controls.winfo_reqheight()
        if scope.controls.show_waterfall:
            controls+=scope.controls.split_control.winfo_reqheight()+2
        margin=16 if page is rawpage else 30
        available=page.winfo_height()-occupied-controls-panel.winfo_children()[0].winfo_reqheight()-margin
        return min(height,max(74,available-reserve))

    def sync_scope(*_):
        selected=tabs.select()
        inline=inline_scope_open.get()
        inline_scope_label.set('Zwiń widmo i wodospad ▴' if inline else 'Rozwiń widmo i wodospad ▾')
        for page,(body,full_button,size) in inline_scope_hosts.items():
            if inline and selected==page:
                if size is not None:size.pack(side='right',padx=4)
                full_button.pack(side='left',padx=6)
                body.pack(fill='x',pady=(4,0))
            else:
                if size is not None:size.pack_forget()
                full_button.pack_forget()
                body.pack_forget()
        scope.pack_forget()
        if selected==str(scope_page):
            scope.set_compact(False)
            frequency_bar.pack(fill='x',before=scope.controls)
            scope.pack(in_=scope_page,fill='both',expand=True)
        elif inline and selected in inline_scope_hosts:
            frequency_bar.pack_forget()
            scope.set_compact(True,inline_scope_height())
            scope.pack(in_=inline_scope_hosts[selected][0],fill='x')
        if scope.winfo_manager():scope.lift()
    def resize_inline_scope(*_):
        if inline_scope_open.get() and tabs.select() in inline_scope_hosts:
            height=inline_scope_height()
            if int(scope.canvas.cget('height'))!=height:scope.canvas.configure(height=height)
    inline_scope_open.trace_add('write',sync_scope)
    tabs.bind('<Configure>',resize_inline_scope,add='+')
    live_network.canvas.bind('<Configure>',resize_inline_scope,add='+')
    scope.controls.on_options_changed=resize_inline_scope
    try:
        fields=('lat','lon','mc_name','mc_role','position_received_at','last_seen')
        (session/'nodes.json').write_text(json.dumps({key:{field:value[field] for field in fields if field in value} for key,value in live_network.model.registry.items()},ensure_ascii=False),encoding='utf-8')
    except OSError:events.put(('log','Nie zapisano początkowej bazy GPS sesji.\n'))
    # Keep Start, Stop and the explicit restore button visible on every card.
    map_fold=Fold([controls,status_label,buttons,savebar],tabs)
    view_expanded=[False]
    def expand_map(value):
        if not value:full_view.set(False)
        view_expanded[0]=value
        owner=getattr(controls,'_dock_owner',None)
        if owner:owner.set_full(value)
        if value:map_fold.hide()
        else:map_fold.show()
        if value:full_view.set(True)
        app.attributes('-fullscreen',bool(value))
        live_network.set_expanded(value and tabs.select()==str(live_network))
        expand_button.configure(text='Przywróć widok · Esc' if value else 'Powiększ widok · F11')
    expand_button=ttk.Button(quickbar,text='Powiększ widok · F11',command=lambda:expand_map(not view_expanded[0]))
    expand_button.pack(side='right',padx=4)
    from level_meter import LevelMeter
    LevelMeter(quickbar,health).pack(side='right',padx=4)
    from view_layout import FullView
    full_view=FullView(frame,tabs,[('Start odbioru',start),('Stop odbioru',stop_rx),('Wyjdź · Esc',lambda:expand_map(False))],
                       window=app,restore=lambda:expand_map(False))
    ttk.Button(session_tools,text='Stan odbiornika',command=lambda:health_popup(app,health_text)).pack(side='left',padx=4)
    history_window=[None]
    def replay_iq(path,*,offset=None,input_swap=None):
        from session_iq import read_capture
        if state['thread'] and state['thread'].is_alive():
            raise ValueError('Zatrzymaj bieżący odbiór przed ponownym dekodowaniem.')
        z,rate,center=read_capture(path)
        recorded=dict(rate=rate,frequency=center)
        if offset is not None:
            if multi_mode.get()!=MODES[0]:
                raise ValueError('Do dekodowania częstotliwości wybranej na widmie ustaw Pojedynczy preset.')
            recorded.update(offset=offset,swap=input_swap)
        c=config(**recorded)
        if c['input_kind']!='iq':
            raise ValueError('Wybierz źródło I/Q w ustawieniach dekodera.')
        c['reception_id']=time.monotonic_ns()
        if not submit(z,rate,c,f'Historia I/Q · {path.parent.parent.name}/{path.parent.name}',replay=True):
            raise ValueError('Bufor dekodera jest pełny. Spróbuj po zakończeniu dekodowania.')
    def open_history():
        from session_history import Window
        if history_window[0] and not history_window[0].closed:history_window[0].w.lift();return
        history_window[0]=Window(app,OUT,on_replay=replay_iq)
    ttk.Button(buttons,text='Historia sesji',command=open_history).pack(side='left',padx=4)
    live_network.on_expand=expand_map
    app.bind('<F11>',lambda e:expand_map(not view_expanded[0]) if current_view[0]=='mesh' else None)
    app.bind('<Escape>',lambda e:expand_map(False) if view_expanded[0] and current_view[0]=='mesh' else None)
    tabs.bind('<<NotebookTabChanged>>',lambda e:live_network.set_expanded(view_expanded[0] and tabs.select()==str(live_network)),add='+')
    tabs.bind('<<NotebookTabChanged>>',sync_scope,add='+')
    app.bind('<<RadioMeshThemeChanged>>',lambda e:live_network.draw() if live_network.winfo_ismapped() else None,add='+')
    from rpt_scan import Panel as RptScan
    def rpt_on_map(key,info):
        if key not in live_network.model.favorites:live_network.favorites_only.set(False)
        live_network.route_display.set('Wszystkie węzły')
        live_network.model.rebuild();live_network.resume_live();live_network.follow.set(False)
        if live_network.mode.get()=='Graf sieci':live_network.mode.set('Mapa offline — Europa')
        live_network.geo_center=(info['lat'],info['lon']);live_network.geo_span=.3
        live_network.zoom=1.;live_network.pan=[0.,0.];live_network.selected_node=key
        tabs.select(live_network);live_network.draw()
    rpt_scan=RptScan(tabs,live_network.model,on_map=rpt_on_map);tabs.add(rpt_scan,text='Usłyszane węzły')
    rpt_scan.on_registry_changed=live_network.refresh_registry
    add_inline_scope(rpt_scan,before=rpt_scan.pack_slaves()[0])
    from collections import Counter
    from reception_status import DecodeTiming
    mesh_counts=Counter()
    mesh_timing=DecodeTiming()
    mesh_routes=Counter()
    mesh_hops=Counter()
    mesh_last_hop=['—']
    mesh_trials=[]
    mesh_trial=[None]
    mesh_diagnostics=tk.StringVar()
    meshpage=ttk.Frame(tabs,padding=12)
    tabs.add(meshpage,text='Diagnostyka Mesh')
    add_inline_scope(meshpage)
    ttk.Label(meshpage,text='Diagnostyka Mesh',style='Title.TLabel').pack(anchor='w')
    mesh_summary=tk.StringVar(value='Czekam na dane z odbiornika.')
    summary_label=ttk.Label(meshpage,textvariable=mesh_summary,style='MainMuted.TLabel')
    summary_label.pack(anchor='w',pady=(4,6))
    meshpage.bind('<Configure>',lambda e:summary_label.configure(wraplength=max(140,e.width-24)),add='+')
    from mesh_tools import Disclosure, ReceptionChart, Timeline, copies_report, numbered_test
    mesh_chart=ReceptionChart(meshpage)
    mesh_chart.pack(fill='x',pady=(0,6))
    mesh_toolbar=ttk.Frame(meshpage)
    mesh_toolbar.pack(fill='x',pady=(0,4))
    timeline=Timeline(tabs,lambda row: open_timeline_frame(row))
    tabs.add(timeline,text='Oś czasu')
    tab_labels={
        chatpage:('Rozmowa','Rozmowa'),
        rawpage:('Wszystkie ramki','Ramki'),
        scope_page:('Widmo i wodospad','Widmo'),
        live_network:('Mapa sieci Live','Mapa'),
        rpt_scan:('Usłyszane węzły','Węzły'),
        meshpage:('Diagnostyka Mesh','Mesh'),
        timeline:('Oś czasu','Czas'),
    }
    tab_counts={rawpage:'0'}
    compact_tabs=False
    def update_tab_caption(page):
        label=tab_labels[page][compact_tabs]
        if page in tab_counts:label+=f' ({tab_counts[page]})'
        if tabs.tab(page,'text')!=label:tabs.tab(page,text=label)
    def resize_tab_captions(event):
        nonlocal compact_tabs
        compact_tabs=event.width<1000
        for page in tab_labels:update_tab_caption(page)
    tabs.bind('<Configure>',resize_tab_captions,add='+')
    add_inline_scope(timeline,before=timeline.pack_slaves()[0])
    settings_marker=None
    timeline_refresh_at=0.0
    def redraw_mesh_charts(_):
        if mesh_chart.winfo_ismapped():mesh_chart.draw()
        if timeline.winfo_ismapped():timeline.draw()
    app.bind('<<RadioMeshThemeChanged>>',redraw_mesh_charts,add='+')
    mesh_copy_status=tk.StringVar()
    trial_status=tk.StringVar(value='Porównanie: rozpocznij próbę podczas odbioru.')

    def toggle_mesh_trial():
        active=mesh_trial[0]
        config=state.get('receiver_config')
        now=time.perf_counter()
        if active is None:
            if not config or not state['thread'] or not state['thread'].is_alive():
                trial_status.set('Uruchom odbiór przed rozpoczęciem próby.')
                return
            mesh_trial[0]=dict(config=config,start=now,started_at=time.time(),utc=time.strftime('%Y-%m-%d %H:%M:%S UTC',time.gmtime()),
                               device=state.get('receiver_source'),frames=0,unique=set(),rssi=[],snr=[],decode=0.0)
            trial_button.configure(text='Zakończ próbę')
            trial_status.set('Próba trwa. Zakończ ją przed zmianą ustawień.')
            return
        mesh_trial[0]=None
        trial_button.configure(text='Rozpocznij próbę')
        if active['config'] is not config:
            trial_status.set('Ustawienia odbiornika zmieniły się w trakcie próby. Rozpocznij nową.')
            return
        mesh_trials.append(dict(active, duration=max(.01,now-active['start'])))
        del mesh_trials[:-2]
        trial_status.set(f'Zapisano wynik w porównaniu ({len(mesh_trials)}/2). Raport można skopiować.')

    def copy_mesh_report():
        report=mesh_diagnostics.get()
        if not report:
            return
        captured_at=time.strftime('%Y-%m-%d %H:%M:%S UTC',time.gmtime())
        try:
            app.clipboard_clear()
            app.clipboard_append(f'RadioMesh IQ · Diagnostyka Mesh · {captured_at}\n\n{report}')
        except tk.TclError:
            mesh_copy_status.set('Nie udało się skopiować raportu. Spróbuj ponownie.')
        else:
            mesh_copy_status.set(f'Skopiowano raport · {captured_at}')

    def save_mesh_report():
        report=mesh_diagnostics.get()
        if not report:
            return
        captured_at=time.strftime('%Y-%m-%d_%H-%M-%S_UTC',time.gmtime())
        path=filedialog.asksaveasfilename(parent=app,title='Zapisz diagnostykę Mesh',
                                         initialfile=f'Diagnostyka-Mesh-{captured_at}.txt',
                                         defaultextension='.txt',filetypes=[('Raport tekstowy','*.txt')])
        if path:
            try:
                Path(path).write_text(f'RadioMesh IQ · Diagnostyka Mesh · {captured_at}\n\n{report}\n',encoding='utf-8')
            except OSError as error:
                messagebox.showerror('Zapis raportu',str(error),parent=app)
            else:
                mesh_copy_status.set(f'Zapisano {Path(path).name}')

    mesh_copy_button=ttk.Button(mesh_toolbar,text='Kopiuj raport',command=copy_mesh_report,state='disabled',style='MainStart.TButton')
    mesh_copy_button.pack(side='left')
    mesh_save_button=ttk.Button(mesh_toolbar,text='Zapisz raport TXT',command=save_mesh_report,state='disabled')
    mesh_save_button.pack(side='left',padx=6)
    trial_button=ttk.Button(mesh_toolbar,text='Rozpocznij próbę',command=toggle_mesh_trial)
    trial_button.pack(side='left',padx=6)
    ttk.Label(meshpage,textvariable=mesh_copy_status,style='MainMuted.TLabel').pack(anchor='w')
    ttk.Label(meshpage,textvariable=trial_status,style='MainMuted.TLabel').pack(anchor='w')
    def layout_mesh_chart(_=None):
        showing_details=mesh_tools_drawer.body.winfo_manager() or mesh_report_drawer.body.winfo_manager()
        if showing_details and meshpage.winfo_height()<510:
            mesh_chart.pack_forget()
        elif not mesh_chart.winfo_manager():
            mesh_chart.pack(fill='x',before=mesh_toolbar,pady=(0,6))
    mesh_tools_drawer=Disclosure(meshpage,'Narzędzia pomiarowe',layout_mesh_chart)
    mesh_tools_drawer.pack(fill='x',pady=(6,2))
    mesh_tools_bar=mesh_tools_drawer.body

    def show_mesh_copies():
        window=tk.Toplevel(app)
        window.title('Kopie wiadomości i odstępy')
        window.geometry('860x540')
        output=ScrolledText(window,wrap='word')
        output.pack(fill='both',expand=True)
        output.insert('1.0',copies_report(messages))
        output.configure(state='disabled')

    def mark_antenna_change():
        from tkinter import simpledialog
        note=simpledialog.askstring('Zmiana anteny','Nazwa anteny lub krótka notatka:',parent=app)
        if note and note.strip():
            rpt_scan.activity_markers.append((time.time(),f'Antena: {note.strip()}'))

    def arm_failed_iq():
        with save_lock:
            if save_failed_iq.is_set():
                save_failed_iq.clear()
                failed_iq_request[0]=None
                return
            elif saving.is_set():
                failed_iq_request[0]=time.monotonic_ns()
                save_failed_iq.set()
                return
        messagebox.showinfo('Zapis diagnostyczny I/Q','Najpierw włącz zapis sesji.',parent=app)

    def show_frequency_offsets():
        from mesh_tools import frequency_offsets
        window=tk.Toplevel(app)
        window.title('Odchyłka częstotliwości LoRa')
        window.geometry('760x460')
        output=ScrolledText(window,wrap='word')
        output.pack(fill='both',expand=True)
        output.insert('1.0',frequency_offsets(frame_records.values()))
        output.configure(state='disabled')

    def open_numbered_test():
        numbered_test(app,lambda:frame_records.values(),
                      lambda:{**health.input_counters(),'Pominięte fragmenty':state['drops']})
    for index,(label,action) in enumerate((
        ('Kopie i odstępy',show_mesh_copies),('Pomiar numerowany',open_numbered_test),
        ('Oznacz zmianę anteny',mark_antenna_change),('Odchyłka RF',show_frequency_offsets),
    )):
        ttk.Button(mesh_tools_bar,text=label,command=action).grid(row=index//2,column=index%2,sticky='w',padx=2,pady=2)
    failed_iq_button=ttk.Button(mesh_tools_bar,text='Zapisz I/Q bez ramek',command=arm_failed_iq)
    failed_iq_button.grid(row=2,column=0,columnspan=2,sticky='w',padx=2,pady=2)
    from tkinter.scrolledtext import ScrolledText
    mesh_report_drawer=Disclosure(meshpage,'Szczegóły raportu',layout_mesh_chart)
    mesh_report_drawer.pack(fill='both',expand=True,pady=(2,0))
    mesh_report_view=ScrolledText(mesh_report_drawer.body,wrap='word',height=6,state='disabled',relief='flat',padx=10,pady=8)
    mesh_report_view.pack(fill='both',expand=True,pady=(6,0))
    meshpage.bind('<Configure>',layout_mesh_chart,add='+')
    rendered_mesh_report=''
    def toggle_node_favorite(key):
        try:
            if not live_network.model.toggle_favorite(key):return
        except OSError as error:
            from tkinter import messagebox
            messagebox.showerror('Ulubione węzły',f'Nie udało się zapisać ulubionych.\n{error}',parent=app)
            return
        rpt_scan.refresh()
        live_network.draw()
    rpt_scan.on_favorite=live_network.on_favorite=toggle_node_favorite
    from heard_nodes import Visibility
    def apply_network_visibility(values):
        live_network.filter_networks(values);rpt_scan.refresh()
    network_visibility=Visibility(protocol,multi_mode,apply_network_visibility)
    network_visibility.toolbar(live_network.network_options)
    # Keep switches above the list, separate from role/search controls.
    node_switch_bar=ttk.Frame(rpt_scan);node_switch_bar.pack(fill='x',before=rpt_scan.winfo_children()[1])
    network_visibility.toolbar(node_switch_bar);network_visibility.update()
    def route_on_map(r):
        route_window.withdraw();live_network.set_records([r]);tabs.select(live_network)
    route_panel.on_select=route_on_map
    from tkinter.font import Font
    chat_size=tk.StringVar(value='11')
    frame_size=tk.StringVar(value='10')
    chat_font=Font(root=app,family='Segoe UI',size=11)
    chat_bold=Font(root=app,family='Segoe UI',size=11,weight='bold')
    chat_meta=Font(root=app,family='Segoe UI',size=10)
    frame_font=Font(root=app,family='Segoe UI',size=10)
    frame_bold=Font(root=app,family='Segoe UI',size=10,weight='bold')
    font_sizes=('8','9','10','11','12','14','16','18','20')

    def text_size_picker(bar, variable):
        ttk.Label(bar,text='Czcionka:').pack(side='left')
        ttk.Combobox(bar,textvariable=variable,values=font_sizes,
                     state='readonly',width=3).pack(side='left',padx=(4,10))

    chat_body=ttk.Frame(chatpage);chat_body.pack(fill='both',expand=True)
    conversation=tk.Text(chat_body,wrap='word',state='disabled',font=chat_font,padx=18,pady=8,relief='flat',highlightthickness=0)
    scroll=ttk.Scrollbar(chat_body,command=conversation.yview);scroll.pack(side='right',fill='y')
    conversation.configure(yscrollcommand=scroll.set);conversation.pack(fill='both',expand=True)
    conversation.bind('<Configure>',resize_inline_scope,add='+')
    from ui_theme import palette
    def style_chat_text(w):
        w.tag_configure('heading',font=chat_meta,foreground=palette()['muted'],spacing1=8)
        w.tag_configure('body',spacing1=3,spacing3=3)
        w.tag_configure('meta',font=chat_meta,foreground=palette()['muted'],lmargin1=10,lmargin2=10)
        w.tag_configure('message-end',spacing3=8)
        w.tag_configure('route-link',foreground=palette()['accent'],font=chat_meta,underline=True)
    style_chat_text(conversation)
    messages=Messages();frame_records={};conversation_records={}
    rpt_scan.activity_records=lambda:frame_records.values()
    mesh_activity_updated=0.0
    chat_dirty={}
    chat_filter=('', '', '', '')
    matching_chat=set()
    open_chat_routes=set()

    def update_chat_font(*_):
        size=int(chat_size.get()) if chat_size.get() in font_sizes else 9
        chat_font.configure(size=size)
        chat_bold.configure(size=size)
        chat_meta.configure(size=size-1)

    chat_size.trace_add('write',update_chat_font)
    def chat_networks():
        """Networks that get their own column (UX53-r33): only when several
        networks are received together and no single network is filtered."""
        from heard_nodes import selected
        if chat_filter[0]:return set()
        nets=set(selected(protocol.get(),multi_mode.get()))
        if len(nets)<2:return nets
        return nets|{chat_columns.network_of(i['record']) for i in messages.items.values() if id(i) in matching_chat}
    def clear_chat_views():
        for w in chat_views.all_texts():
            w.configure(state='normal');w.delete('1.0','end');w.configure(state='disabled')
        conversation_records.clear()
    def render_chat(only=None):
        if chat_views.arrange(chat_networks()):
            clear_chat_views();chat_dirty.clear()
            chat_dirty.update((id(item),item) for item in messages.items.values() if id(item) in matching_chat)
            only=None;update_split_switch()
        changes=chat_dirty if only is None else only
        if not changes:return
        from ui_theme import sender_color
        from route_panel import route_groups
        tops={}
        def open_view(w):
            if w in tops:return
            tops[w]=w.yview()[0]<=.02
            w.mark_set('chat-view',w.index('@0,0'))
            w.mark_gravity('chat-view','right')
            w.configure(state='normal')
        for w in chat_views.texts():open_view(w)
        for number,item in changes.items():
            tag=f'conversation-{number}'
            conversation=chat_views.target(item['record']);open_view(conversation)
            ranges=conversation.tag_ranges(tag)
            start_index=ranges[0] if ranges else '1.0'
            if ranges:conversation.delete(*ranges)
            if number not in matching_chat:
                conversation_records.pop(tag,None)
                continue
            conversation.mark_set('chat-insert',start_index)
            def insert(value,style,*actions):
                tags=(style,tag,'chat-action',*actions) if actions else (style,tag)
                conversation.insert('chat-insert',value,tags)
            r=item['record']
            sender=str(r.get('from') or 'Nadawca nieznany')
            sender_tag=f'sender-{number}'
            conversation.tag_configure(sender_tag,foreground=sender_color(sender),font=chat_bold)
            insert(f"{item['first']}  ·  {r.get('mc_channel') or r.get('chan') or 'Kanał nieznany'}  ·  ",'heading','route-toggle')
            insert(sender+'\n',sender_tag,'heading','route-toggle')
            content=(r.get('summary') if r.get('proto') in ('lora_aprs','aprs_afsk','meshcom') else r.get('text')) or '[Brak odczytanej treści]'
            insert(content+'\n','body')
            opened=number in open_chat_routes
            insert(f"{'▾' if opened else '▸'} Szczegóły\n",'route-link','route-toggle')
            if opened:
                regions=region_message_label(item['receptions'])
                if regions:insert('Region / scope: '+regions+'\n','meta')
                insert(f"Odebrano: {item['count']}× · ostatnio {item['last']} · {r.get('confidence','candidate')}\n",'meta')
                for index,(label,record,count) in enumerate(route_groups(item['receptions'])):
                    at=time.strftime('%H:%M:%S',time.localtime(record['received_at'])) if record.get('received_at') else '—'
                    insert(f'    {label} · {count}× · ostatnio {at} · ','meta')
                    insert('Pokaż na mapie\n','route-link',f'route-map-{index}')
                if r.get('proto')=='meshcore' and len(item['receptions'])>1:
                    insert('    Porównaj dwie kopie…\n','route-link','route-compare')
            end=conversation.index('chat-insert')
            conversation.tag_add('message-end',f'{end} - 1 chars',end)
            conversation_records[tag]=item
        if only is None:chat_dirty.clear()
        for w,at_top in tops.items():
            w.configure(state='disabled')
            if at_top:w.yview_moveto(0)
            else:w.yview('chat-view')
            w.mark_unset('chat-view','chat-insert')
        update_chat_title()
    from view_controls import ChatFollow,FrameFilters
    chat_follow=ChatFollow(chatpage,conversation,render_chat)
    chat_follow.pack(fill='x',before=chat_body,pady=4)
    scroll.configure(command=chat_follow.scroll)
    filters=ttk.Frame(chatpage)
    def toggle_chat_filters():
        if filters.winfo_manager():filters.pack_forget()
        else:filters.pack(fill='x',before=chat_body,padx=4,pady=(0,5))
        update_chat_title()
    filter_toggle=ttk.Button(chat_follow,text='Filtry ▾',command=toggle_chat_filters)
    filter_toggle.pack(side='right',padx=4)
    font_picker=ttk.Frame(chat_follow)
    font_picker.pack(side='right')
    text_size_picker(font_picker,chat_size)
    import chat_columns
    split_switch=chat_columns.SplitSwitch(chat_follow)
    def update_split_switch(*_):
        from heard_nodes import selected
        several=len(selected(protocol.get(),multi_mode.get()))>=2
        if several and not split_switch.winfo_manager():split_switch.pack(side='left',padx=(10,4),after=chat_follow.latest_button)
        elif not several and split_switch.winfo_manager():split_switch.pack_forget()
    network=ttk.Combobox(filters,values=('Wszystkie','MeshCore','Meshtastic','MeshCom','APRS'),state='readonly',width=11)
    network.current(0)
    network.pack(side='left',padx=2)
    chat_fields=[]
    for label in ('Kanał','Nadawca','Treść'):
        ttk.Label(filters,text=label).pack(side='left',padx=(6,2))
        field=ttk.Entry(filters,width=13)
        field.pack(side='left',fill='x',expand=True)
        chat_fields.append(field)
    def update_chat_title():
        count=len(matching_chat)
        total=len(messages.items)
        tab_counts[chatpage]=f'{count}/{total}' if any(chat_filter) else str(total)
        update_tab_caption(chatpage)
        if chat_views.shown:
            per_network={}
            for item in messages.items.values():
                if id(item) in matching_chat:
                    key=chat_columns.network_of(item['record']);per_network[key]=per_network.get(key,0)+1
            chat_views.counts(per_network)
        filter_toggle.configure(text=('Filtry aktywne' if any(chat_filter) else 'Filtry')+(' ▴' if filters.winfo_manager() else ' ▾'))
    def apply_chat_filter(event=None):
        nonlocal chat_filter
        chat_filter=('' if network.current()==0 else network.get().casefold(),
                     *(field.get().strip().casefold() for field in chat_fields))
        matching_chat.clear()
        matching_chat.update(id(item) for item in messages.items.values() if matches_filter(item['record'],*chat_filter))
        clear_chat_views()
        chat_dirty.clear()
        chat_dirty.update((id(item),item) for item in messages.items.values() if id(item) in matching_chat)
        chat_follow.latest()
        update_chat_title()
    def clear_chat_filter():
        network.current(0)
        for field in chat_fields:field.delete(0,'end')
        apply_chat_filter()
    network.bind('<<ComboboxSelected>>',apply_chat_filter)
    for field in chat_fields:field.bind('<Return>',apply_chat_filter)
    ttk.Button(filters,text='Filtruj',command=apply_chat_filter).pack(side='left',padx=4)
    ttk.Button(filters,text='Wyczyść filtry',command=clear_chat_filter).pack(side='left')
    from frame_presentation import sender,confidence
    cols=('capture','timestamp','type','channel','confidence','sf','bw','route','summary','region','sender','network')
    frame_header=ttk.Frame(rawpage)
    frame_header.pack(fill='x')
    ttk.Label(frame_header,text='Wszystkie ramki',style='Title.TLabel').pack(side='left',padx=4,pady=(2,4))
    size_tools=ttk.Frame(frame_header)
    size_tools.pack(side='right')
    text_size_picker(size_tools,frame_size)
    rawpanes=ttk.Panedwindow(rawpage,orient='vertical');rawpanes.pack(fill='both',expand=True)
    from preferences import PaneLayout
    raw_layout=PaneLayout(rawpanes,lower_grows=False)
    tablepage=ttk.Frame(rawpanes);previewpage=ttk.Frame(rawpanes)
    rawpanes.add(tablepage,weight=4);rawpanes.add(previewpage,weight=1)
    def initialize_raw_layout(event=None):
        raw_layout.apply('normal',[.78])
    rawpanes.bind('<Configure>',initialize_raw_layout)
    rawpanes.bind('<Configure>',resize_inline_scope,add='+')
    tablepage.rowconfigure(0,weight=1);tablepage.columnconfigure(0,weight=1)
    tree=ttk.Treeview(tablepage,columns=cols,show='headings',height=12,selectmode='browse',style='Packet.Mesh.Treeview')
    packet_style=ttk.Style(app)
    row_padding=max(4,int(packet_style.lookup('Treeview','rowheight') or 26)-frame_font.metrics('linespace'))
    for key,label,width,minimum in (
        ('timestamp','Czas',88,68),('network','Sieć',104,72),('sender','Nadawca',135,76),('channel','Kanał',102,58),
        ('type','Typ',105,49),('summary','Treść',345,86),('region','Region',102,63),
        ('route','Trasa',135,58),('capture','Nr',52,44),('sf','SF',45,40),
        ('bw','BW [Hz]',74,62),('confidence','Pewność',105,78),
    ):
        tree.heading(key,text=label,anchor='w')
        tree.column(key,width=width,minwidth=minimum,stretch=False,
                    anchor='center' if key in ('capture','sf','bw') else 'w')
    from table_layout import FitColumns,short_path
    frame_table=FitColumns(tree,heading_font=frame_bold)

    def update_frame_font(*_):
        size=int(frame_size.get()) if frame_size.get() in font_sizes else 9
        frame_font.configure(size=size)
        frame_bold.configure(size=size)
        packet_style.configure('Packet.Mesh.Treeview',font=frame_font,rowheight=frame_font.metrics('linespace')+row_padding)
        packet_style.configure('Packet.Mesh.Treeview.Heading',font=frame_bold)
        frame_table.fit()

    frame_size.trace_add('write',update_frame_font)
    update_frame_font()
    tree.tag_configure('even',background=palette()['raised'])
    tree.tag_configure('odd',background=palette()['panel'])
    for net in chat_columns.ORDER:  # UX53-r33: colour band per network
        tree.tag_configure(f'{net}-even',background=chat_columns.tint(net,palette()['raised']))
        tree.tag_configure(f'{net}-odd',background=chat_columns.tint(net,palette()['panel']))
    rawscroll=ttk.Scrollbar(tablepage,orient='vertical',command=tree.yview)
    rawhorizontal=ttk.Scrollbar(tablepage,orient='horizontal',command=tree.xview)
    tree.configure(yscrollcommand=rawscroll.set,xscrollcommand=rawhorizontal.set)
    tree.grid(row=0,column=0,sticky='nsew');rawscroll.grid(row=0,column=1,sticky='ns');rawhorizontal.grid(row=1,column=0,sticky='ew')
    rawpreview=tk.Text(previewpage,wrap='word',height=5,state='disabled',font=frame_font,padx=16,pady=12,background='#ffffff',foreground='#203139',relief='flat')
    previewscroll=ttk.Scrollbar(previewpage,command=rawpreview.yview);previewscroll.pack(side='right',fill='y')
    rawpreview.configure(yscrollcommand=previewscroll.set);rawpreview.pack(fill='both',expand=True)
    def show_preview(event=None):
        selection=tree.selection();r=frame_records.get(selection[0]) if selection else None
        route_panel.set_records([r] if r else [])
        rawpreview.configure(state='normal');rawpreview.delete('1.0','end')
        if r:
            rawpreview.insert('end',f"{sender(r)} · {confidence(r)}\n")
            rawpreview.insert('end','Region / scope: '+region_label(r)+'\n')
            from table_layout import full_path
            rawpreview.insert('end',f"Fragment {r['capture']} • {r.get('mc_type',r.get('proto','?'))} • Kanał: {r.get('mc_channel','—')}\nNadawca: {r.get('from','—')} → {r.get('to','—')}\nŚcieżka z nagłówka pakietu:\n{full_path(r)}\nCzas: {frame_time(r)} • {r.get('confidence','nieokreślona')}\n\n{r.get('text') or r.get('summary','Brak odczytanej treści')}\n")
            rawpreview.insert('end',f"\nParametry: SF {r.get('sf','—')} · BW {r.get('bw','—')} Hz · RSSI {r.get('rssi','—')} · SNR {r.get('snr','—')}\n")
            if r.get('proto') in ('lora_aprs','aprs_afsk','meshcom'):
                rawpreview.insert('end','\n'+r.get('summary','')+'\n'+r.get('interpretation_status','')+'\n')
        else:rawpreview.insert('end','Zaznacz ramkę, aby zobaczyć pełną treść, trasę, region i parametry odbioru. Dwuklik otwiera zapis RAW.')
        rawpreview.configure(state='disabled')
    tree.bind('<<TreeviewSelect>>',show_preview)
    def show_frame_route(r):
        route_panel.set_records([r]);route_window.deiconify();route_window.lift()
    def show_frame_map(r):
        if live_network.mode.get()=='Graf sieci':live_network.mode.set('Mapa offline — Europa')
        route_on_map(r)
    from frame_actions import Actions
    frame_actions=Actions(rawpage,tree,frame_records,show_frame_route,show_frame_map)
    frame_actions.pack(fill='x',before=rawpanes,pady=4)
    technical_columns=tk.BooleanVar(value=False)
    standard_columns=('timestamp','network','sender','channel','type','summary','region','route')
    def set_frame_columns():
        tree.configure(displaycolumns=standard_columns+('capture','sf','bw','confidence') if technical_columns.get() else standard_columns)
        frame_table.fit()
        if 'frame_split' in state:state['frame_split'].schedule()
    ttk.Checkbutton(frame_actions,text='Kolumny techniczne',variable=technical_columns,command=set_frame_columns).pack(side='right',padx=8)
    set_frame_columns();show_preview()
    frame_filters=FrameFilters(rawpage,tree,frame_records)
    frame_switch=chat_columns.NetworkSwitch(frame_header,frame_filters.network)
    frame_filters.on_networks=frame_switch.update
    def receiving_networks():
        from heard_nodes import selected
        return selected(protocol.get(),multi_mode.get())
    # UX53-r33: one table per network, side by side, when several networks are received.
    frame_split=chat_columns.TableColumns(tree,tablepage,lambda row:chat_columns.network_of(frame_records.get(row,{})),
                                          scope=receiving_networks,single=lambda:frame_filters.network.get()!=frame_filters.ALL,
                                          on_open=lambda row:show_details(frame_records[row]) if row in frame_records else None)
    frame_filters.on_apply=frame_split.schedule;state['frame_split']=frame_split
    from heard_nodes import network as node_network
    node_split=chat_columns.TableColumns(rpt_scan.tree,rpt_scan.tree.master,
                                         lambda key:node_network(live_network.model.registry.get(key,{})),
                                         scope=receiving_networks,mutable=True,on_open=lambda key:rpt_scan.show_map())
    rpt_scan.split=node_split;node_split.schedule()
    def toggle_frame_filters():
        if frame_filters.winfo_manager():
            frame_filters.pack_forget()
            filters_button.configure(text='Filtry ▾')
        else:
            frame_filters.pack(fill='x',before=frame_actions,pady=4)
            filters_button.configure(text='Filtry ▴')
        rawpage.after_idle(resize_inline_scope)
    filters_button=ttk.Button(frame_header,text='Filtry ▾',command=toggle_frame_filters)
    filters_button.pack(side='right',padx=4)
    def map_frame_in_table(record):
        matches=[row for row,r in frame_records.items() if r.get('capture')==record.get('capture') and r.get('raw_hex')==record.get('raw_hex') and identity(r)[1]==identity(record)[1]]
        if matches:
            frame_filters.reset();tabs.select(rawpage);tree.selection_set(matches[0]);tree.focus(matches[0]);tree.see(matches[0]);show_preview()
        else:live_network.detail.set(live_network.detail.get()+'\nTa ramka nie znajduje się już w tabeli.')
    def open_timeline_frame(row):
        if row in frame_records:
            frame_filters.reset()
            tabs.select(rawpage)
            tree.selection_set(row)
            tree.focus(row)
            tree.see(row)
            show_preview()
    live_network.on_frame=map_frame_in_table
    def tune_from_map(row):
        """Repeater clicked on the map: tune the Radio view to it (UX53-r31)."""
        radio=open_scanner('Radio')
        if radio:show_view('radio');radio.use_reference(row)
    live_network.on_tune=tune_from_map
    def show_details(record,title='Odebrana ramka — szczegóły'):
        window=tk.Toplevel(app);window.title(title);window.geometry('800x600')
        text=tk.Text(window,wrap='word',font=frame_font)
        detail_scroll=ttk.Scrollbar(window,command=text.yview);detail_scroll.pack(side='right',fill='y')
        text.configure(yscrollcommand=detail_scroll.set);text.pack(fill='both',expand=True)
        text.insert('end',json.dumps(record,ensure_ascii=False,indent=2));text.configure(state='disabled')
    def details(event):
        selected=tree.identify_row(event.y)
        if selected in frame_records:show_details(frame_records[selected])
    tree.bind('<Double-1>',details)
    def conversation_details(event):
        conversation=getattr(event,'widget',None) or chat_text
        for tag in conversation.tag_names(f'@{event.x},{event.y}'):
            item=conversation_records.get(tag)
            if item:
                show_details({'record':item['record'],'routes':dict(item['routes']),'receptions':item['receptions']},'Rozmowa — RAW odebranych kopii')
                return 'break'
    def conversation_cursor(event):
        conversation=getattr(event,'widget',None) or chat_text
        index=conversation.index(f'@{event.x},{event.y}')
        cursor='xterm'
        if 'chat-action' in conversation.tag_names(index) and conversation.get(index)!='\n':
            bounds=conversation.bbox(index)
            if bounds:
                x,y,width,height=bounds
                if x<=event.x<x+width and y<=event.y<y+height:
                    cursor='hand2'
        if conversation.cget('cursor')!=cursor:
            conversation.configure(cursor=cursor)
    def conversation_route(event):
        conversation=getattr(event,'widget',None) or chat_text
        tags=conversation.tag_names(f'@{event.x},{event.y}')
        for tag in tags:
            item=conversation_records.get(tag)
            if item:
                if 'route-toggle' in tags:
                    number=id(item)
                    open_chat_routes.symmetric_difference_update({number})
                    render_chat({number:item})
                    return 'break'
                if 'route-compare' in tags:
                    from heard_nodes import position
                    from route_panel import compare_receptions
                    model=live_network.model
                    compare_receptions(app,item['receptions'],
                                       lambda prefix:position(model.registry.get(model.resolve(prefix),{})),
                                       route_on_map)
                    return 'break'
                action=next((name for name in tags if name.startswith('route-map-')),None)
                if action:
                    from route_panel import route_groups
                    routes=route_groups(item['receptions'])
                    route_on_map(routes[int(action.removeprefix('route-map-'))][1])
                    return 'break'
                route_panel.set_records(item['receptions'],include_history=False);route_window.deiconify();route_window.lift();return
    def bind_chat_text(w):
        w.bind('<Double-1>',conversation_details)
        w.bind('<Motion>',conversation_cursor,add='+')
        w.bind('<Leave>',lambda event:event.widget.configure(cursor='xterm'),add='+')
        w.bind('<Button-1>',conversation_route)
    chat_text=conversation
    bind_chat_text(conversation)
    def make_chat_text(parent):
        w=tk.Text(parent,wrap='word',state='disabled',font=chat_font,padx=12,pady=6,relief='flat',highlightthickness=0)
        style_chat_text(w);bind_chat_text(w);chat_follow.watch(w)
        c=palette();w.configure(background=c['panel'],foreground=c['text'],insertbackground=c['accent'],selectbackground=c['soft'],selectforeground=c['text'])
        return w
    chat_views=chat_columns.Columns(chat_body,conversation,scroll,make_chat_text,chat_follow.scrolled)
    chat_follow.views=chat_views.texts
    chat_columns.listen(lambda:render_chat())
    for variable in (protocol,multi_mode):
        variable.trace_add('write',lambda *_:(update_split_switch(),app.after_idle(render_chat),
                                              state['frame_split'].schedule() if 'frame_split' in state else None,
                                              rpt_scan.split.schedule() if getattr(rpt_scan,'split',None) else None))
    update_split_switch()
    ttk.Label(advanced,text='candidate = rozpoznanie niepotwierdzone kryptograficznie. Szczegóły CRC: decoder.log. Brak tekstu może oznaczać szyfrowanie.').pack(anchor='w')
    logbox=tk.Text(frame,height=4,wrap='word',font=('Consolas',9),background='#f4f8f9',foreground='#52666d',relief='flat')
    def toggle_log():
        if logbox.winfo_manager():logbox.pack_forget()
        else:logbox.pack(fill='x',pady=6)
    ttk.Button(session_tools,text='Dziennik',command=toggle_log).pack(side='left')
    def clear_screen():
        live_network.clear()
        route_panel.history.clear()
        route_panel.set_records([])
        state['epoch']+=1
        mesh_counts.clear()
        mesh_timing.clear()
        timeline.clear()
        rpt_scan.activity_markers.clear()
        mesh_routes.clear()
        mesh_hops.clear()
        mesh_last_hop[0]='—'
        if mesh_trial[0] is not None:
            mesh_trial[0]=None
            trial_button.configure(text='Rozpocznij próbę')
            trial_status.set('Wyczyszczono widok i przerwano bieżącą próbę.')
        messages.items.clear();messages.sequence=0
        chat_dirty.clear()
        matching_chat.clear()
        open_chat_routes.clear()
        for w in chat_views.all_texts():
            for tag in conversation_records:w.tag_delete(tag)
        conversation_records.clear()
        frame_filters.clear();frame_records.clear();tree.delete(*tree.get_children());frame_split.schedule()
        frame_filters.update_choices()
        state['verified_frames']=0
        show_preview()
        clear_chat_views()
        chat_follow.latest()
        logbox.delete('1.0','end')
        update_chat_title();tab_counts[rawpage]='0';update_tab_caption(rawpage)
        scope.rows.fill(-120);scope.config_key=None;scope.photo=None;scope.latest=None;scope.canvas.delete('all')
        scope.info.set('Widok wyczyszczony. Oczekiwanie na kolejne próbki.')
        visuals.clear()
        status.set('Ekran wyczyszczony. Pliki zapisane na dysku pozostają bez zmian.')
    next_paint=0.0
    scope_timer=None
    def poll_scope():
        nonlocal preview_speed, next_paint, scope_timer
        # Nothing to draw when the spectrum is not on screen (other tab, minimised window).
        if not scope.winfo_manager() or not scope.winfo_viewable() or full_view.plot_paused or stop.is_set():
            preview_speed=0
            next_paint=0.0
            visuals.clear()
            scope_timer=app.after(50,poll_scope)
            return
        speed=scope.controls.variables['speed'].get()
        rate=int(speed) if speed in ('1','2','5','8','12','15') else int(scope.controls.default_speed)
        now=time.monotonic()
        if rate!=preview_speed:
            preview_speed=rate
            next_paint=now
        if now>=next_paint:
            try:frame=visuals.popleft()
            except IndexError:frame=None
            if frame is None:
                scope_timer=app.after(5,poll_scope)
                return
            samples,sample_rate,config,epoch=frame
            if epoch==state['epoch']:scope.update_signal(samples,sample_rate,config)
            interval=1/rate
            next_paint=max(next_paint+interval,now+interval/2)
        scope_timer=app.after(max(1,math.ceil((next_paint-time.monotonic())*1000)),poll_scope)
    gain_assistant=[None]
    def auto_gain_step(running):
        """Slow software gain control for RTL-SDR single-preset mesh reception."""
        active=state.get('receiver_config') or {}
        eligible=(running and not stop.is_set() and auto_gain.get()
                  and state.get('receiver_source','').startswith('RTL')
                  and active.get('multi_mode',MODES[0])==MODES[0]
                  and active.get('protocol') in ('meshcore','meshtastic','lora_aprs','meshcom')
                  and not alternating.get() and retuner.timer is None)
        if not eligible:
            if not running:gain_assistant[0]=None
            return
        from gain_control import AutoGain,nearest
        if gain_assistant[0] is None or gain_assistant[0].gain!=nearest(active.get('gain') or 20.7):
            gain_assistant[0]=AutoGain(active.get('gain') or 0)
        new=gain_assistant[0].update(health.level_measurement(),bool(state.get('energy_active')) or jobs.qsize()>0)
        if new is None:return
        rtlvars['gain'].set(f'{new:g}')
        events.put(('log',f'Auto gain: {new:g} dB — {gain_assistant[0].reason}.\n'))
        retuner.apply(f'Auto gain {new:g} dB')
    def poll():
        # One failing refresh must never stop the loop: buttons (Stop), status
        # and frames are all updated from here.
        try:poll_body()
        except Exception as error:
            if not state.get('poll_error_reported'):
                state['poll_error_reported']=True;callback_error(type(error),error,error.__traceback__)
        finally:app.after(20 if not events.empty() else 100,poll)
    def poll_body():
        nonlocal mesh_activity_updated, settings_marker, timeline_refresh_at, rendered_mesh_report
        from receiver_controls import sync_controls
        sync_controls(app,state['thread'],stop)
        # Limit event ingestion time, then paint once per batch. Radio and
        # decoder queues are independent; no reception is dropped here.
        deadline=time.perf_counter()+.008
        packets_changed=False
        route_batch=[]
        for index in range(100):
            if index and time.perf_counter()>=deadline:break
            try:kind,value=events.get_nowait()
            except queue.Empty:break
            if kind=='generation':
                epoch,kind,value=value
                if epoch!=state['epoch']:continue
            if kind=='status':status.set(value)
            elif kind=='alternating_text':append_alternating_text(value)
            elif kind in ('mesh_queued','mesh_dropped'):
                mesh_counts[kind]+=1
                timeline.record('burst' if kind=='mesh_queued' else 'drops',stamp=value)
            elif kind=='mesh_completed':
                outcome,record_count,(reports,accepted,failures),queue_wait,decode_wall,queued_at,capture_stamp=value
                if outcome=='decoded' and decode_wall is not None:
                    mesh_timing.add(queue_wait,decode_wall)
                    if mesh_trial[0] is not None and queued_at>=mesh_trial[0]['start']:
                        mesh_trial[0]['decode']+=decode_wall
                mesh_counts['completed']+=1
                mesh_counts['errors']+=outcome=='error'
                mesh_counts['empty']+=outcome=='decoded' and record_count==0
                mesh_counts['crc_reports']+=reports
                mesh_counts['crc_ok']+=accepted
                mesh_counts['crc_failures']+=failures
                if accepted:
                    timeline.record('crc',accepted,stamp=capture_stamp)
                if failures:
                    timeline.record('bad_crc',failures,stamp=capture_stamp)
            elif kind=='packet':
                n,r=value
                summary=' ↵ '.join((r.get('summary') if r.get('proto') in ('lora_aprs','aprs_afsk','meshcom') else r.get('text') or r.get('summary','')).splitlines())
                r.setdefault('received_at',time.time())
                live_network.feed({'capture':n,**r},redraw=False)
                aprs_gate.offer(r)
                rpt_scan.feed(r)
                route_batch.append({'capture':n,**r})
                timestamp=frame_time(r)
                short_time=timestamp[11:19] if len(timestamp)>19 and timestamp[4:5]=='-' else timestamp.split(' · ')[0]
                radio_window=scanner_windows.get('Radio')
                if radio_window is not None and not radio_window.closed:
                    try:radio_window.show_mesh_result(short_time,sender(r),r.get('mc_channel') or r.get('chan') or '—',
                                                      r.get('mc_type',r.get('proto','?')),summary,network=chat_columns.network_of(r))
                    except tk.TclError:pass
                stripe='odd' if len(frame_records)%2 else 'even'
                packet_network=chat_columns.network_of(r)
                row=tree.insert('',0,tags=(f'{packet_network}-{stripe}',),values=(
                    n,short_time,r.get('mc_type',r.get('proto','?')),r.get('mc_channel') or r.get('chan') or '—',
                    r.get('confidence','nieokreślona'),r.get('sf'),r.get('bw'),short_path(r),summary,region_label(r),sender(r),
                    chat_columns.label(packet_network)))
                frame_records[row]={'capture':n,**r}
                timeline.record('frames',stamp=r['received_at'],row=row,
                                label=f"{short_time} · {r.get('proto','—')} · {sender(r)} · {r.get('mc_type','—')}")
                frame_filters.added(row,frame_records[row])
                frame_split.schedule()
                if r.get('confidence')=='verified':state['verified_frames']=state.get('verified_frames',0)+1
                # Selection is explicit: automatic selection would pin Live to
                # the first received frame and suppress all subsequent routes.
                packets_changed=True
                item=messages.add(r,n)
                if item and item['count']==1:
                    timeline.record('messages',stamp=r['received_at'])
                packet_protocol=r.get('proto')
                if packet_protocol in ('meshcore','meshtastic'):
                    mesh_counts[packet_protocol]+=1
                    if item:
                        mesh_counts[packet_protocol+'_text']+=1
                        if item['count']>1:
                            mesh_counts[packet_protocol+'_copies']+=1
                    if r.get('confidence')=='candidate':mesh_counts[packet_protocol+'_candidate']+=1
                    if r.get('decrypted') is False and (packet_protocol=='meshtastic' or r.get('mc_type') in ('GRP_TXT','TXT_MSG')):
                        mesh_counts[packet_protocol+'_encrypted']+=1
                    if packet_protocol=='meshcore':
                        from route_panel import hops
                        path,_=hops(r)
                        if path:
                            mesh_routes[' → '.join(path)]+=1
                            for prefix in reversed(path):
                                resolved=live_network.model.resolve(prefix)
                                if resolved in live_network.model.registry:
                                    from heard_nodes import name
                                    mesh_last_hop[0]=f'{name(live_network.model.registry[resolved],resolved)} ({prefix})'
                                    break
                    elif isinstance(r.get('hops'),int):
                        mesh_hops[r['hops']]+=1
                    trial=mesh_trial[0]
                    if trial is not None and r.get('received_at',0)>=trial['started_at']:
                        trial['frames']+=1
                        if item:
                            trial['unique'].add(id(item))
                        for field in ('rssi','snr'):
                            value=r.get(field)
                            if isinstance(value,(float,int)) and not isinstance(value,bool) and math.isfinite(value):
                                trial[field].append(value)
                else:mesh_counts['other']+=1
                if item:
                    number=id(item)
                    if matches_filter(item['record'],*chat_filter):
                        matching_chat.add(number)
                        chat_dirty[number]=item
                        chat_follow.received()
                    elif number in matching_chat:
                        matching_chat.discard(number)
                        chat_dirty[number]=item
            else:
                logbox.insert('end',value+'\n' if kind=='gap' else value);logbox.see('end')
        if route_batch:route_panel.add_records(route_batch)
        if packets_changed:
            tab_counts[rawpage]=str(len(frame_records))
            update_tab_caption(rawpage)
            frame_filters.update_choices()
        from frame_presentation import signal_status
        running=bool(state['thread'] and state['thread'].is_alive())
        auto_gain_step(running)
        mode_status='Zatrzymywanie' if running and stop.is_set() else 'Odbiór' if running else 'Gotowy'
        compact_status=f'{mode_status} · Ramki: {len(frame_records)} · Wiadomości: {len(messages.items)}'
        active_phase=state.get('alternating_phase') if running and not stop.is_set() else None
        update_readout_mode()
        second_status='Odbiór naprzemienny zatrzymany'
        if active_phase:
            frequency,mode=active_phase
            second_status=f'Nasłuch: {frequency/1e6:.6f} MHz · {mode or "MeshCore + Meshtastic"}'
        if second_status!=alternating_status.get():alternating_status.set(second_status)
        if jobs.qsize():compact_status+=f' · W kolejce: {jobs.qsize()}'
        diagnostics=signal_status(running,stop.is_set(),state.get('receiver_source',source.get()),state.get('receiver_config',{}),len(frame_records),state.get('verified_frames',0),state['drops'])
        from reception_status import stages
        diagnostics+='\n'+stages(state.get('samples',0),state.get('sample_at',0),state.get('bursts',0),len(frame_records),len(messages.items),running,jobs.qsize())
        if jobs.qsize():diagnostics+=f' · najstarszy oczekuje {jobs.oldest_wait():.0f} s'
        if state.get('receiver_config',{}).get('lora_engine')=='cpp':diagnostics+=' · C++'
        if jobs.qsize() and not cancel_button.winfo_manager():
            if receiver_label.winfo_manager():cancel_button.pack(side='right',padx=4,before=receiver_label)
            else:cancel_button.pack(side='right',padx=4)
        elif not jobs.qsize() and cancel_button.winfo_manager():
            cancel_button.pack_forget()
        iq_label='Anuluj oczekujący zapis I/Q' if save_next_iq.is_set() else 'Zapisz następny fragment I/Q'
        if iq_button.cget('text')!=iq_label:iq_button.configure(text=iq_label)
        activity='Aktywność ponad próg · bez potwierdzonej ramki' if running and state.get('energy_active') else ' '
        if activity.strip():
            timeline.record('energy')
        pending=jobs.qsize()
        if pending:
            timeline.record('queue',pending)
        active_config=state.get('receiver_config')
        if running and active_config and active_config is not settings_marker:
            settings_marker=active_config
            config_label=' · '.join(f'{label}: {active_config[key]}' for key,label in (
                ('frequency','RF [Hz]'),('gain','Gain [dB]'),('multi_mode','Tryb'),
                ('protocol','Protokół'),('sf','SF'),('bw','BW [Hz]')) if key in active_config)
            rpt_scan.activity_markers.append((time.time(),config_label))
        if tabs.select()==str(timeline) and time.monotonic()-timeline_refresh_at>=1:
            timeline.draw()
            timeline.refresh_selection()
            timeline_refresh_at=time.monotonic()
        if activity!=activity_status.get():activity_status.set(activity)
        if compact_status!=receiver_status.get():receiver_status.set(compact_status)
        update_pulse(running)
        if diagnostics!=receiver_diagnostics.get():receiver_diagnostics.set(diagnostics)
        if tabs.select()==str(rpt_scan) and time.monotonic()-mesh_activity_updated>=1:
            rpt_scan.refresh_activity()
            mesh_activity_updated=time.monotonic()
        if tabs.select()==str(meshpage):
            from reception_status import trial_summary
            failed_label='Anuluj zapis I/Q bez ramek' if save_failed_iq.is_set() else 'Zapisz I/Q bez ramek'
            if failed_iq_button.cget('text')!=failed_label:failed_iq_button.configure(text=failed_label)
            noise=state.get('noise_floor')
            noise_label=f'{noise:.1f} dBFS' if noise is not None else 'brak pomiaru'
            input_health=health.input_summary()
            counts=mesh_counts
            mesh_chart.update_counts(counts)
            crc_count=str(counts['crc_ok']) if counts['crc_reports'] else '—'
            overview=(f"Fragmenty: {counts['mesh_queued']}   ·   CRC OK (C++): {crc_count}   ·   "
                      f"W kolejce: {pending}   ·   Unikalne wiadomości: {len(messages.items)}")
            if overview!=mesh_summary.get():mesh_summary.set(overview)
            crc=(f"Poprawny CRC: {counts['crc_ok']} · błędy CRC: {counts['crc_failures']} · raporty: {counts['crc_reports']}"
                 if counts['crc_reports'] else 'Brak raportów CRC z dekodera natywnego.')
            report=(
                f"{diagnostics}\n\n"
                f"Wejście odbiornika\n{input_health}\nTło detektora energii: {noise_label}\n\n"
                f"{mesh_timing.summary()}\n\n"
                f"Fragmenty od wyczyszczenia widoku\n"
                f"Przyjęte do kolejki: {counts['mesh_queued']} · zakończone: {counts['completed']}\n"
                f"Bez rekordów: {counts['empty']} · błędy przetwarzania: {counts['errors']} · odrzucone przez pełną kolejkę: {counts['mesh_dropped']} · anulowane: {counts['cancelled']}\n\n"
                f"Warstwa radiowa (próby dekodera C++)\n{crc}\n"
                "Próby CRC mogą obejmować wielu kandydatów i profile. Liczniki dotyczą prób dekodera.\n\n"
                f"MeshCore · rekordy: {counts['meshcore']} · niepotwierdzone: {counts['meshcore_candidate']} · z treścią rozmowy: {counts['meshcore_text']}\n"
                f"Meshtastic · rekordy: {counts['meshtastic']} · niepotwierdzone: {counts['meshtastic_candidate']} · z treścią rozmowy: {counts['meshtastic_text']}\n"
                f"Szyfrowane bez odczytu · MeshCore: {counts['meshcore_encrypted']} · Meshtastic: {counts['meshtastic_encrypted']}\n"
                f"Inne lub nierozpoznane: {counts['other']} · unikalne wiadomości w rozmowie: {len(messages.items)}\n\n"
                f"MeshCore · najczęstsze ścieżki: {', '.join(f'{path} ({count}×)' for path,count in mesh_routes.most_common(3)) or '—'}\n"
                f"Ostatni rozpoznany przeskok: {mesh_last_hop[0]} · kolejne kopie wiadomości MeshCore: {counts['meshcore_copies']}\n"
                f"Meshtastic · przeskoki z dekodera: {', '.join(f'{hop}: {count} ramek' for hop,count in sorted(mesh_hops.items())) or '—'}\n\n"
                f"{trial_summary(mesh_trials)}"
            )
            if report!=mesh_diagnostics.get():
                mesh_diagnostics.set(report)
                mesh_copy_button.state(['!disabled'])
                mesh_save_button.state(['!disabled'])
            if mesh_report_drawer.body.winfo_manager() and report!=rendered_mesh_report:
                rendered_mesh_report=report
                position=mesh_report_view.yview()[0]
                mesh_report_view.configure(state='normal')
                mesh_report_view.delete('1.0','end')
                mesh_report_view.insert('1.0',report)
                mesh_report_view.configure(state='disabled')
                mesh_report_view.yview_moveto(position)
        health_text.set(health.summary(jobs.qsize(),jobs.queued_bytes(),bool(state['busy']),state.get('decode_wall'),state['drops'],latency=state.get('decode_latency')))
        if packets_changed:update_chat_title()
        if chat_dirty:
            if tabs.select()==str(chatpage) and not chat_follow.paused:render_chat()
    def close():
        if scope_timer is not None:app.after_cancel(scope_timer)
        retuner.cancel()
        if history_window[0] and not history_window[0].closed:history_window[0].close()
        raw_layout.capture()
        preferences.save({'panes':raw_layout.ratios,'node_panes':rpt_scan.layout.ratios,'route_panes':route_panel.layout.ratios,'radio_hidden':radio_fold.hidden,'advanced':advanced_open.get(),'tab':tabs.index(tabs.select()),'center':live_network.geo_center,'scale':live_network.geo_span,'map_mode':live_network.mode.get(),'follow':live_network.follow.get()})
        stop.set();closing.set()
        from decoder_pool import pool
        pool.close()
        for window in scanner_windows.values():
            if not window.closed:window.close()
        if aviation_window[0] and not aviation_window[0].closed:aviation_window[0].close()
        if cw_window[0] and not cw_window[0].closed:cw_window[0].close()
        if sstv_window[0] and not sstv_window[0].closed:sstv_window[0].close()
        if radiosonde_window[0] and not radiosonde_window[0].closed:radiosonde_window[0].close()
        if broadcast_window[0]:broadcast_window[0].close()
        app.destroy()
    from preferences import Preferences,map_view
    show_hints=tk.BooleanVar(value=False)
    preferences=Preferences('mesh',app,dict(variables,**rtlvars,auto_gain=auto_gain,show_hints=show_hints,**rsp.vars,**{'waterfall_'+k:v for k,v in scope.controls.variables.items()},protocol=protocol,source=source,multi_mode=multi_mode,swap=swap,audio_channel=audio_channel,chat_size=chat_size,frame_size=frame_size,frame_scope_size=frame_scope_size),{'device':device,'preset':preset})
    preferences.variables.update(chat_scope_size=inline_scope_sizes[str(chatpage)],
                                 map_scope_size=inline_scope_sizes[str(live_network)],
                                 timeline_rows=timeline.list_height)
    preferences.factory_values.update(chat_scope_size='Średni',map_scope_size='Niski',
                                      timeline_rows='Auto')
    preferences.restore();change_protocol();source_changed();refresh()
    from user_profiles import Profiles
    profiles=Profiles(preferences,lambda:bool((state['thread'] and state['thread'].is_alive()) or retuner.timer is not None),lambda:(change_protocol(),source_changed(),refresh()))
    from receiver_defaults import Defaults
    def reset_changed():
        if source.get().startswith('Audio FM'):
            protocol.set('aprs_afsk');variables['frequency'].set('144800000')
        change_protocol(clear=False);source_changed(clear=False)
        if source.get().startswith(('RTL','SDRplay')):variables['threshold'].set('4')
    defaults=Defaults(controls,preferences,profiles.busy,reset_changed,scope,status)
    ttk.Button(buttons,text='Moje profile',command=profiles.open).pack(side='left',padx=4)
    extra=preferences.restore()
    raw_layout.ratios=extra.get('panes',{})
    rpt_scan.layout.ratios=extra.get('node_panes',{})
    route_panel.layout.ratios=extra.get('route_panes',{})
    live_network.geo_center,live_network.geo_span=map_view(extra,live_network.geo_center,live_network.geo_span)
    if extra.get('map_mode') in ['Graf sieci','Mapa ulic — OpenStreetMap','Mapa offline — Europa']:live_network.mode.set(extra['map_mode'])
    live_network.follow.set(extra.get('follow',True) is True)
    from module_layout import Dock
    readout_mode=tk.StringVar()
    readout_frequency=tk.StringVar()
    def update_readout_mode(*_):
        labels={'meshcore':'MeshCore','meshtastic':'Meshtastic','meshcom':'MeshCom','lora_aprs':'LoRa APRS','aprs_afsk':'APRS AFSK'}
        mode=multi_mode.get()
        selected=labels.get(protocol.get(),protocol.get()) if mode==MODES[0] else mode
        phase=state.get('alternating_phase') if not stop.is_set() else None
        frequency,emission=phase or (variables['frequency'].get(),None)
        display_mode=emission or selected
        if readout_mode.get()!=display_mode:readout_mode.set(display_mode)
        if readout_frequency.get()!=str(frequency):readout_frequency.set(str(frequency))
    update_readout_mode()
    dock=Dock(frame,[header,navigation,quickbar],controls,[buttons,savebar],readout_frequency,readout_mode,source,readout_host=receiver_readout)
    # Left list, like the bands in the Radio window: every network and channel visible at once.
    from side_list import SideList
    from meshtastic_mode import PRESETS as MT_PRESETS
    from meshcom import PRESETS as MESHCOM_PRESETS
    def channel_label(p):
        text=p['title'].replace(' (',' ').replace(')','').replace('Warszawa — wiki.868.band / MediumFast EU868','Warszawa MediumFast').replace('433MHz','433').replace('Czech Republic','Czechy')
        return text if 'frequency' not in p or p['frequency'] in text else f"{text} · {p['frequency']}"
    europe=('EU/UK (Narrow)','Czech Republic (Narrow)','EU 433MHz (Long Range)','EU 433MHz (Narrow)','EU/UK (Deprecated)')
    meshcore_eu=[p for name in europe for p in PRESETS if p['title']==name]
    meshcore_rest=[p for p in PRESETS if p['title'] not in europe]
    network_groups=[
        ('MeshCore + Meshtastic',[(('meshcore',MODES[3],None),'Obie sieci EU868 razem')],True),
        ('MeshCore',[(('meshcore',MODES[1],None),'Wszystkie presety EU868'),
                     *[(('meshcore',None,p['title']),channel_label(p)) for p in meshcore_eu],
                     ('Inne kraje',[(('meshcore',None,p['title']),channel_label(p)) for p in meshcore_rest])],True),
        ('Meshtastic',[(('meshtastic',MODES[2],None),'Wszystkie presety EU868'),
                       *[(('meshtastic',None,p['title']),channel_label(p)) for p in MT_PRESETS if 'frequency' in p]],True),
        ('MeshCom',[(('meshcom',None,MESHCOM_PRESETS[0]['title']),'EU 433.175 · SF11'),
                    (('meshcom',None,MESHCOM_PRESETS[1]['title']),'BE / ON 433.175 · SF10')],True),
        ('APRS',[(('lora_aprs',None,LORA_PRESETS[0]['title']),'LoRa APRS 433.775'),
                 (('aprs_afsk',None,AFSK_PRESETS[0]['title']),'APRS 144.800 AFSK')],True),
    ]
    def pick_network(key):
        proto,mode,title=key
        status.set('Uruchamianie: '+network_list.tree.item(network_list.items[key],'text')+'…')
        run_network(proto,mode,title)
    network_list=SideList(dock.body,'Sieci i kanały',network_groups,pick_network,width=290,
                          hint='Kliknięcie ustawia kanał i włącza odbiór.')
    network_list.pack(side='left',fill='y',before=dock.workspace)
    network_list.auto_hide(app,blocked=lambda:full_view.active)
    def current_network(*_):
        proto=protocol.get();mode=multi_mode.get()
        if mode!=MODES[0]:key=({MODES[1]:'meshcore',MODES[2]:'meshtastic',MODES[3]:'meshcore'}.get(mode,proto),mode,None)
        else:
            index=preset.current()-1
            key=(proto,None,active_presets[index]['title']) if 0<=index<len(active_presets) else None
        network_list.mark(key)
    for variable in (protocol,multi_mode):dock.traces.append((variable,variable.trace_add('write',lambda *_:app.after_idle(current_network))))
    preset.bind('<<ComboboxSelected>>',lambda e:app.after_idle(current_network),add='+')
    app.after_idle(current_network)
    # Long help texts filled most of the settings drawer. Keep the settings,
    # show the explanations only on request (remembered in preferences).
    hint_prefixes=('Dekoder LoRa C++','Rozmiar zależy od pasma','Pakiety pojawiają się','Auto gain: program',
                   'RTL: USB 1 MS/s','Audio FM: mono/stereo')
    hint_vars={str(v) for v in (source_hint,preset_info,alternating_help)}
    def collect_hints(widget,found):
        for child in widget.winfo_children():
            if isinstance(child,ttk.Label):
                text=str(child.cget('text'));var=str(child.cget('textvariable'))
                if text.startswith(hint_prefixes) or (var and var in hint_vars):found.append(child)
            collect_hints(child,found)
        return found
    hint_labels=collect_hints(controls,[])
    hidden_hints={}
    def apply_hints(*_):
        if show_hints.get():
            for label,(info,previous) in list(hidden_hints.items()):
                options={k:v for k,v in info.items() if k!='in'}
                try:
                    if previous is not None and previous.winfo_manager()=='pack':label.pack(in_=info['in'],after=previous,**options)
                    else:label.pack(in_=info['in'],**options)
                except tk.TclError:pass
            hidden_hints.clear()
        else:
            for label in hint_labels:
                if label in hidden_hints or label.winfo_manager()!='pack':continue
                info=label.pack_info();slaves=info['in'].pack_slaves();index=slaves.index(label)
                hidden_hints[label]=(info,slaves[index-1] if index>0 else None)
                label.pack_forget()
    hints_toggle=ttk.Checkbutton(controls,text='Pokaż opisy i podpowiedzi',variable=show_hints)
    hints_toggle.pack(anchor='w',padx=2,pady=(0,4),before=selector)
    dock.bind_scroll(hints_toggle)
    show_hints.trace_add('write',apply_hints)
    apply_hints()
    # One clear order in the receiver drawer: 1 receiver, 2 what to receive, 3 advanced (folded).
    section_font=('Segoe UI',10,'bold')
    headings=[ttk.Label(controls,text=text,font=section_font) for text in ('1 · Odbiornik','2 · Co odbierać','3 · Więcej opcji')]
    advanced_button.destroy()
    advanced_button=ttk.Button(controls,text='Ustawienia zaawansowane ▾',command=toggle_advanced)
    rsp.anchor=row
    order=[defaults.button,hints_toggle,headings[0],row,rsp.frame,headings[1],selector,presetrow,alternating_check,
           alternating_panel,headings[2],advanced_button,advanced]
    packed={widget:widget.pack_info() for widget in controls.pack_slaves()}
    for widget in packed:widget.pack_forget()
    for widget in order:
        if widget in headings:widget.pack(anchor='w',padx=2,pady=(12,2))
        elif widget is advanced_button:widget.pack(fill='x',padx=2,pady=3)
        elif widget in packed:
            info=dict(packed[widget]);info.pop('in',None);widget.pack(**info)
    for widget,info in packed.items():
        if widget not in order:
            info=dict(info);info.pop('in',None);widget.pack(**info)
    for widget in (*headings,advanced_button):dock.bind_scroll(widget)
    # The audio-input list only matters for Malahit / audio sources: hide it for RTL-SDR and SDRplay.
    audio_inputs=[widget for widget in row.winfo_children() if widget is not sourcebox]
    def show_audio_inputs(*_):
        audio=not source.get().startswith(('RTL','SDRplay'))
        for widget in audio_inputs:
            if audio and not widget.winfo_manager():widget.pack(side='top',fill='x',padx=2,pady=3)
            elif not audio:widget.pack_forget()
    source.trace_add('write',show_audio_inputs);show_audio_inputs()
    full_view.add_readout(dock.readout)
    dock.traces.extend((variable,variable.trace_add('write',update_readout_mode))
                       for variable in (protocol,multi_mode,variables['frequency']))
    dock.traces.extend(coverage_traces)
    if extra.get('radio_hidden'):toggle_radio()
    if extra.get('advanced'):toggle_advanced()
    index=extra.get('tab',0)
    if isinstance(index,int) and 0<=index<len(tabs.tabs()):tabs.select(index)
    def warm_decoder():
        from decoder_pool import pool
        try:
            pool.warmup(decoder_environment())
        except (OSError, RuntimeError) as error:
            events.put(('log',f'Wstępne uruchomienie dekodera: {error}\n'))

    if FROZEN:
        app.after(250,lambda:threading.Thread(target=warm_decoder,daemon=True).start())
    app.protocol('WM_DELETE_WINDOW',close);poll();poll_scope();app.mainloop()

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--sdrplay-helper':
        from sdrplay_input import helper_main
        sys.exit(helper_main(sys.argv[2]))
    if len(sys.argv)>1 and sys.argv[1]=='--verify-bundle':
        from platform_paths import resource
        from rtl_input import executable as rtl_executable,bias_executable
        from ft8_mode import decode_audio
        from network_http import _opener
        from native_lora import engine
        from native_protocols import library
        assets=['public-channels.json','region-catalog.json','map-land.geojson','map-offline-details.json','LICENSE.txt']
        assert all(resource(name).is_file() for name in assets)
        checks={}
        for name,exe in [('rtl',rtl_executable()),('bias',bias_executable())]:
            result=subprocess.run([str(exe),'-h'],capture_output=True,timeout=10,creationflags=0x08000000 if os.name=='nt' else 0)
            assert result.returncode in (0,1),f'{name}: {result.returncode}'
            assert result.stdout or result.stderr
            checks[name]=True
        assert decode_audio(np.zeros(180000,dtype=np.float32))==[]
        assert decode_audio(np.zeros(90000,dtype=np.float32),mode='FT4')==[]
        _opener()
        engine()
        library()
        checks.update(ft8=True,ft4=True,assets=True,tls=True,cpp=True)
        Path(sys.argv[2]).write_text(json.dumps(checks),encoding='utf-8')
    elif len(sys.argv)>1 and sys.argv[1]=='--decoder-server':
        from decoder_service import serve
        serve(sys.argv[2])
    elif len(sys.argv)>1 and sys.argv[1]=='--decode-digital':
        from digital_decode import decode_wav
        result=decode_wav(sys.argv[2],json.loads(Path(sys.argv[3]).read_text(encoding='utf-8-sig')))
        Path(sys.argv[4]).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    elif len(sys.argv)>1 and sys.argv[1]=='--decode-adsb':
        from aviation import packet,Aircraft,PPM
        import re
        path=Path(sys.argv[2]);records=[];planes=Aircraft();base=time.time()
        if path.suffix.lower()=='.wav':
            z,rate=read_wav(path)
            if rate!=2000000:raise ValueError('ADS-B: WAV I/Q 2 MS/s.')
            ppm=PPM()
            for pos in range(0,len(z),20000):
                records.extend(packet(raw,base+t) for raw,t in ppm.feed(z[pos:pos+20000]))
        else:
            for i,line in enumerate(path.read_text(encoding='ascii').splitlines()):
                match=re.fullmatch(r'\s*\*?([0-9a-fA-F]{28});?\s*',line)
                if match:
                    rec=packet(match[1],base+i*.03)
                    if rec:records.append(rec)
        for rec in records:planes.feed(rec)
        Path(sys.argv[3]).write_text(json.dumps({'records':records,'aircraft':planes.rows},ensure_ascii=False,indent=2),encoding='utf-8')
    elif len(sys.argv)>1 and sys.argv[1]=='--replay-rtl':
        from replay_rtl import replay
        replay(sys.argv[2],sys.argv[3])
    elif len(sys.argv)>1 and sys.argv[1]=='--decode-wav':
        # Headless receive-only verification of the same pipeline as the GUI.
        cfg=json.loads(Path(sys.argv[3]).read_text(encoding='utf-8'))
        directory=Path(sys.argv[4]);directory.mkdir(parents=True,exist_ok=True)
        z,rate=read_audio_wav(sys.argv[2],cfg.get('audio_channel',0)) if cfg.get('protocol')=='aprs_afsk' and cfg.get('input_kind')=='audio' else read_wav(sys.argv[2])
        decode(z,rate,cfg,directory)
    elif len(sys.argv)>1 and sys.argv[1]=='--decode':
        with open(sys.argv[3],'w',encoding='utf-8') as output:
            sys.stdout=sys.stderr=output
            try:
                import decoder_entry
                decoder_entry.process_file(sys.argv[2])
            except Exception:
                import traceback
                traceback.print_exc();sys.exit(1)
    else:main()




