"""Live SSTV / WEFAX preview and WAV replay in the RadioMesh IQ theme."""
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk

import numpy as np

from frequency_controls import parse
from digital_spectrum import Spectrum, preview_samples
from sstv import Decoder, pcm_float, read_wav, receive_rtl, write_png
import wefax
from ui_theme import selector


PRESETS = {
    'KF · SSTV 20 m': (14230000, 'USB'),
    'ISS · 437,550 MHz': (437550000, 'NFM'),
    'ISS · 145,800 MHz': (145800000, 'NFM'),
}

# Weather fax (DWD Pinneberg, published carriers 3855 / 7880 / 13882,5 kHz): USB dial = carrier − 1,9 kHz.
WEFAX_PRESETS = {
    'DWD Pinneberg · 3855 kHz': (3853100, 'USB'),
    'DWD Pinneberg · 7880 kHz': (7878100, 'USB'),
    'DWD Pinneberg · 13882,5 kHz': (13880600, 'USB'),
}
KINDS = ('SSTV', 'WEFAX')


from view_layout import fit_window


class Window:
    def __init__(self, parent, available, output):
        self.available = available
        self.output = Path(output)
        self.thread = None
        self.stop = threading.Event()
        self.events = queue.SimpleQueue()
        self.closed = False
        self.rf_live = False
        self.frame = None
        self.photo = None
        self.lines = 0
        self.preview_lock = threading.Lock()
        self.preview = None
        self.preview_at = 0.
        self.mode = None
        self.dial = 14230000
        self.start_dial = self.dial
        self.w = tk.Toplevel(parent)
        self.w.title('RadioMesh IQ — SSTV / WEFAX')
        self.kind = tk.StringVar(value='SSTV')
        self.decoder = None
        self.step = 1
        self.wefax = False
        fit_window(self.w,940,860,700,635)
        self.w.protocol('WM_DELETE_WINDOW', self.close)
        body = ttk.Frame(self.w, padding=12)
        body.pack(fill='both', expand=True)
        title = ttk.Frame(body)
        title.pack(fill='x')
        ttk.Label(title, text='SSTV / WEFAX · odbiór obrazów', style='Title.TLabel').pack(side='left')
        selector(title)

        actions = ttk.Frame(body)
        actions.pack(fill='x', pady=6)
        self.start_button = ttk.Button(actions, text='Start RTL-SDR V4', command=self.start, style='Start.TButton')
        self.start_button.pack(side='left')
        self.stop_button = ttk.Button(actions, text='Stop', command=self.stop.set, state='disabled')
        self.stop_button.pack(side='left', padx=5)
        self.wav_button = ttk.Button(actions, text='Otwórz WAV…', command=self.open_wav)
        self.wav_button.pack(side='left')
        self.force_button = ttk.Button(actions, text='Zacznij obraz teraz', command=self.force_start, state='disabled')
        self.save_button = ttk.Button(actions, text='Zapisz PNG…', command=self.save, state='disabled')
        self.save_button.pack(side='right')

        settings = ttk.Frame(body)
        settings.pack(fill='x', pady=(0, 6))
        kind = ttk.Combobox(settings, textvariable=self.kind, values=KINDS, state='readonly', width=7)
        kind.pack(side='left', padx=(0, 5))
        kind.bind('<<ComboboxSelected>>', self.apply_kind)
        self.preset = tk.StringVar(value=next(iter(PRESETS)))
        self.preset_box = preset = ttk.Combobox(settings, textvariable=self.preset, values=tuple(PRESETS), state='readonly', width=20)
        preset.pack(side='left')
        preset.bind('<<ComboboxSelected>>', self.apply_preset)
        self.frequency = tk.StringVar(value='14.230000')
        dial = ttk.Entry(settings, textvariable=self.frequency, width=12)
        dial.pack(side='left', padx=4)
        dial.bind('<Return>', lambda event: self.tune())
        ttk.Button(settings, text='Ustaw MHz', command=self.tune).pack(side='left')
        for direction, text in ((-1, '−'), (1, '+')):
            ttk.Button(settings, text=text, width=3,
                       command=lambda direction=direction: self.tune(direction)).pack(side='left', padx=2)
        self.emission = tk.StringVar(value='USB')
        mode = ttk.Combobox(settings, textvariable=self.emission, values=('USB', 'LSB', 'NFM'), state='readonly', width=5)
        mode.pack(side='left', padx=5)

        details = ttk.Frame(body)
        details.pack(fill='x', pady=(0, 6))
        self.index = tk.StringVar(value='0')
        self.gain = tk.StringVar(value='0')
        self.ppm = tk.StringVar(value='0')
        for label, variable in (('USB', self.index), ('Gain dB (0 AUTO)', self.gain), ('PPM', self.ppm)):
            ttk.Label(details, text=label).pack(side='left', padx=(0, 4))
            ttk.Entry(details, textvariable=variable, width=6).pack(side='left', padx=(0, 8))
        self.channel = tk.StringVar(value='Lewy / mono')
        ttk.Label(details, text='WAV').pack(side='left', padx=(4, 4))
        ttk.Combobox(details, textvariable=self.channel, values=('Lewy / mono', 'Prawy'),
                     state='readonly', width=12).pack(side='left')
        self.slant = tk.StringVar(value='0')
        self.slant_row = ttk.Frame(details)
        ttk.Label(self.slant_row, text='Skos ppm').pack(side='left', padx=(10, 4))
        ttk.Entry(self.slant_row, textvariable=self.slant, width=6).pack(side='left')
        self.status = tk.StringVar(value='Gotowy · rozpoznawanie Robot 36, Martin 1 i PD120 z nagłówka VIS.')
        self.level = tk.StringVar()
        from receiver_health import Monitor
        from level_meter import LevelMeter
        self.health = Monitor()
        ttk.Label(body, textvariable=self.status, wraplength=670).pack(fill='x')
        level_row = ttk.Frame(body)
        level_row.pack(fill='x')
        LevelMeter(level_row, self.health).pack(side='right')
        ttk.Label(level_row, textvariable=self.level, style='MainMuted.TLabel').pack(side='left', fill='x')
        self.progress = ttk.Progressbar(body, maximum=1)
        self.progress.pack(fill='x', pady=5)
        views = ttk.Panedwindow(body, orient='vertical')
        views.pack(fill='both', expand=True)
        self.spectrum = Spectrum(views, monitor=self.health)
        views.add(self.spectrum, weight=1)
        self.image = ttk.Label(views, style='Panel.TLabel', anchor='center',
                               text='Tutaj pojawią się kolejne linie obrazu', borderwidth=0)
        views.add(self.image, weight=2)
        from preferences import PaneLayout, Preferences
        self.view_preferences=Preferences('sstv_view',self.w,
                                          self.spectrum.controls.variables)
        self.view_layout=PaneLayout(views,'Wysokość obrazu')
        self.view_layout.ratios=self.view_preferences.restore().get('panes',{})
        views.bind('<Configure>',lambda event:self.view_layout.apply('normal',[.40]))
        self.locked = (preset, mode, kind)
        self.timer = self.w.after(35, self.poll)

    def audio_preview(self, audio, rate):
        from spectrum_controls import PREVIEW_INPUT_HZ

        now = time.monotonic()
        if not len(audio) or now - self.preview_at < 1 / PREVIEW_INPUT_HZ:
            return
        self.preview_at = now
        samples = preview_samples(audio[-max(1, rate // 8):], rate)
        with self.preview_lock:
            self.preview = samples

    def emit(self, kind, data):
        self.events.put((kind, data))

    def presets(self):
        return WEFAX_PRESETS if self.kind.get() == 'WEFAX' else PRESETS

    def apply_kind(self, event=None):
        wefax_mode = self.kind.get() == 'WEFAX'
        self.preset_box.configure(values=tuple(self.presets()))
        self.preset.set(next(iter(self.presets())))
        if wefax_mode:
            self.force_button.pack(side='left', padx=5, after=self.wav_button)
            self.slant_row.pack(side='left')
            self.status.set('Gotowy · WEFAX 120 linii/min, IOC 576 lub 288 · start po tonie 300/675 Hz i liniach fazowania.')
        else:
            self.force_button.pack_forget()
            self.slant_row.pack_forget()
            self.status.set('Gotowy · rozpoznawanie Robot 36, Martin 1 i PD120 z nagłówka VIS.')
        self.apply_preset()

    def make_decoder(self, rate, emit):
        if self.kind.get() == 'WEFAX':
            try:
                slant = float(self.slant.get().replace(',', '.'))
            except ValueError:
                slant = 0.
            decoder = wefax.Decoder(rate, emit, slant_ppm=max(-2000., min(2000., slant)))
        else:
            decoder = Decoder(rate, emit)
        self.decoder = decoder
        return decoder

    def force_start(self):
        decoder = self.decoder
        if isinstance(decoder, wefax.Decoder):
            decoder.force_start()

    def apply_preset(self, event=None):
        frequency, emission = self.presets()[self.preset.get()]
        self.frequency.set(f'{frequency / 1e6:.6f}')
        self.emission.set(emission)
        self.tune()

    def tune(self, direction=0):
        try:
            step = 500 if self.emission.get() == 'NFM' else 100
            frequency = parse(self.frequency.get()) + direction * step
            if not 500000 <= frequency <= 1766000000:
                raise ValueError('RTL-SDR: częstotliwość poza zakresem 0,5–1766 MHz.')
            if self.rf_live and abs(frequency - self.start_dial) > 50000:
                raise ValueError('Podczas nasłuchu strojenie działa w zakresie ±50 kHz. Dalsza zmiana wymaga Stop i Start.')
        except ValueError as error:
            self.status.set(str(error))
            return False
        self.dial = frequency
        self.frequency.set(f'{frequency / 1e6:.6f}')
        return True

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        if not self.available():
            self.status.set('Zatrzymaj odbiór w drugim oknie RadioMesh IQ.')
            return
        if not self.tune():
            return
        try:
            index, gain, ppm = int(self.index.get()), float(self.gain.get()), int(self.ppm.get())
            if not 0 <= index <= 255 or not 0 <= gain <= 60 or not -200 <= ppm <= 200:
                raise ValueError()
        except ValueError:
            self.status.set('Uzupełnij indeks USB, gain 0–60 dB i PPM od −200 do 200.')
            return
        self.start_dial = self.dial
        config = dict(frequency=self.dial, mode=self.emission.get(), index=index, gain=gain, ppm=ppm,
                      decoder=lambda rate, emit: self.make_decoder(rate, emit))

        def receive():
            return receive_rtl(config, self.stop, lambda: self.dial, self.emit,
                               lambda line: self.emit('rtl', line.strip()),
                               lambda count, level: self.emit('level', (count, level)),
                               on_audio=self.audio_preview, on_input=self.health.feed)

        self.run(receive, live=True)

    def open_wav(self):
        if self.thread and self.thread.is_alive():
            return
        path = filedialog.askopenfilename(parent=self.w, filetypes=[('Audio WAV', '*.wav')])
        if not path:
            return
        channel = int(self.channel.get() == 'Prawy')

        def replay():
            rate, samples = read_wav(path, channel)
            decoder = self.make_decoder(rate, self.emit)
            begin = time.monotonic()
            for start in range(0, len(samples), rate // 10):
                if self.stop.wait(max(0., begin + start / rate / 4 - time.monotonic())):
                    return
                audio = pcm_float(samples[start:start + rate // 10])
                self.health.feed(audio)
                decoder.feed(audio)
                self.audio_preview(audio, rate)
            decoder.feed(np.zeros(rate // 20))

        self.run(replay, live=False)

    def run(self, work, *, live):
        self.stop.clear()
        self.health.reset()
        with self.preview_lock:
            self.preview = None
        self.preview_at = 0.
        self.spectrum.clear()
        self.rf_live = live
        self.received_frame = False
        self.wefax = self.kind.get() == 'WEFAX'
        self.status.set('Oczekiwanie na ton startu WEFAX (300 / 675 Hz)…' if self.wefax else 'Oczekiwanie na nagłówek VIS…')
        self.level.set('Uruchamianie RTL-SDR V4' if live else 'Odtwarzanie WAV · tempo 4×')
        self.start_button.state(['disabled'])
        self.wav_button.state(['disabled'])
        self.stop_button.state(['!disabled'])
        self.force_button.state(['!disabled'])
        for control in self.locked:
            control.configure(state='disabled')

        def worker():
            try:
                work()
                self.emit('done', self.stop.is_set())
            except (RuntimeError, OSError, ValueError) as error:
                self.emit('error', str(error))

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    def save(self):
        if self.frame is None or not self.lines:
            return
        path = filedialog.asksaveasfilename(parent=self.w, defaultextension='.png',
                                           filetypes=[('Obraz PNG', '*.png')], initialdir=self.output)
        if path:
            try:
                write_png(Path(path), self.frame[:self.lines] if self.wefax else self.frame)
                self.level.set(f'Zapisano {Path(path).name} · {self.line_text()}')
            except OSError as error:
                self.level.set(f'Nie udało się zapisać PNG. {error}')

    def line_text(self):
        if self.wefax:
            return f'{self.lines} linii'
        return f'{self.lines}/{self.mode.height} linii'

    def poll(self):
        with self.preview_lock:
            samples, self.preview = self.preview, None
        if samples is not None:
            if getattr(self, 'wefax', False):
                self.spectrum.update_signal(samples, False, [(1500, 'Czerń'), (2300, 'Biel')], 'WEFAX')
            else:
                self.spectrum.update_signal(samples, False, [(1200, 'Sync'), (2300, 'Biel')], 'SSTV')
        while not self.events.empty():
            kind, value = self.events.get_nowait()
            if kind == 'start':
                self.received_frame = True
                self.mode = value
                self.lines = 0
                self.frame = np.zeros((value.height, value.width, 3), dtype=np.uint8)
                self.zoom = 1
                # A weather chart is 1810 px wide: preview every 4th pixel and line, PNG keeps full size.
                self.step = 4 if value.width > 1000 else (2 if value.width > 700 else 1)
                if self.wefax:
                    self.photo = tk.PhotoImage(master=self.w, width=value.width // self.step, height=value.height // self.step)
                    self.image.configure(image=self.photo, text='', anchor='n')
                    self.progress.configure(maximum=1200, value=0)
                else:
                    self.step = 1
                    self.photo = tk.PhotoImage(master=self.w, width=value.width*self.zoom, height=value.height*self.zoom)
                    self.image.configure(image=self.photo, text='', anchor='center')
                    self.progress.configure(maximum=value.height, value=0)
                self.save_button.state(['disabled'])
                self.status.set(f'{value.name} · odebrano ton startu' if self.wefax else f'{value.name} · odebrano nagłówek VIS')
            elif kind == 'row':
                line, rgb = value
                self.frame[line] = rgb
                if self.step > 1:
                    if line % self.step == 0:
                        row = ' '.join('#%02x%02x%02x' % tuple(pixel) for pixel in rgb[::self.step])
                        self.photo.put('{' + row + '}', to=(0, line // self.step))
                else:
                    row = ' '.join('#%02x%02x%02x' % tuple(pixel) for pixel in rgb.repeat(self.zoom, axis=0))
                    self.photo.put(' '.join(['{' + row + '}'] * self.zoom), to=(0,line*self.zoom))
                self.lines = max(line+1, self.lines)
                if self.wefax and self.lines > float(self.progress.cget('maximum')):
                    self.progress.configure(maximum=self.lines + 600)
                self.progress.configure(value=self.lines)
                self.save_button.state(['!disabled'])
                self.status.set(f'{self.mode.name} · {self.line_text()}')
            elif kind == 'complete':
                if self.wefax:
                    self.lines = min(self.lines, value.height)
                    self.mode = value
                    self.frame = self.frame[:value.height]
                    self.progress.configure(maximum=max(1, value.height), value=value.height)
                    self.status.set(f'{value.name} · koniec mapy (ton stopu) · {value.width} × {value.height} · zapisz PNG')
                else:
                    self.status.set(f'{value.name} · kompletny obraz {value.width} × {value.height} · zapisz PNG')
            elif kind == 'lost':
                self.status.set(f'Utracono synchronizację po {value} liniach. Oczekiwanie na kolejny VIS.')
            elif kind == 'unsupported':
                self.status.set(f'Wykryto VIS {value}. Ta odmiana SSTV nie jest obsługiwana.')
            elif kind == 'rtl' and not self.lines:
                self.level.set(value)
            elif kind == 'level':
                self.level.set(f'RTL-SDR V4 · próbki I/Q {value[0]:,} · audio {value[1]:.0f} dBFS · {self.dial/1e6:.6f} MHz')
            elif kind in ('done', 'error'):
                self.rf_live = False
                self.start_button.state(['!disabled'])
                self.wav_button.state(['!disabled'])
                self.stop_button.state(['disabled'])
                self.force_button.state(['disabled'])
                for control in self.locked:
                    control.configure(state='readonly')
                if kind == 'error':
                    self.status.set(value)
                elif value:
                    self.level.set('Odbiór zatrzymany.')
                elif not self.received_frame or not self.lines:
                    self.status.set('Koniec WAV · brak obrazu w obsługiwanym trybie.')
                elif self.wefax:
                    self.status.set(f'Koniec WAV · {self.mode.name} · {self.line_text()} · zapisz PNG')
                elif self.lines < self.mode.height:
                    self.status.set(f'Koniec WAV · częściowy obraz {self.lines}/{self.mode.height} linii.')
        self.timer = self.w.after(35, self.poll)

    def close(self):
        self.view_layout.capture()
        self.view_preferences.save({'panes':self.view_layout.ratios})
        self.closed = True
        self.stop.set()
        self.w.after_cancel(self.timer)
        self.w.destroy()
