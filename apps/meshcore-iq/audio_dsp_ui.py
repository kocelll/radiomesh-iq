"""Radio view: 'DSP ▾' menu (NB / NR / ANF) and the audio spectrogram strip (UX53-r29)."""
import json
import tkinter as tk
from tkinter import ttk

import numpy as np

LEVELS = (('Słaba', .3), ('Średnia', .7), ('Mocna', 1.))
DEFAULTS = dict(nb=False, nr=False, anf=False, nr_level=.7, spectrogram=False)


def load():
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        value = data.get('audio_dsp', {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        value = {}
    value = value if isinstance(value, dict) else {}
    out = dict(DEFAULTS)
    for key in ('nb', 'nr', 'anf', 'spectrogram'):
        out[key] = value.get(key) is True
    level = value.get('nr_level')
    if isinstance(level, (int, float)) and 0 <= level <= 1:
        out['nr_level'] = float(level)
    return out


def save(settings):
    import preferences
    target = preferences.path()
    try:
        try:
            data = json.loads(target.read_text(encoding='utf-8'))
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        data['audio_dsp'] = {key: settings[key] for key in DEFAULTS}
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.audio_dsp.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


def summary(settings, mode=None):
    """Short text for the menu button, e.g. 'DSP: NB NR ▾'. Shows what really works in this mode."""
    names = []
    if settings['nb'] and mode != 'WFM':
        names.append('NB')
    if settings['nr'] and mode != 'WFM':
        names.append('NR')
    if settings['anf'] and mode in (None, 'AM', 'USB', 'LSB'):
        names.append('ANF')
    return ('DSP: ' + ' '.join(names) if names else 'DSP') + ' ▾'


class DspMenu(ttk.Label):
    """One compact clickable label (no taller than the row) with a menu; changes go to `changed(settings)` and are saved."""

    def __init__(self, parent, changed, toggle_spectrogram=None):
        super().__init__(parent, text='DSP ▾', cursor='hand2', padding=(6, 0), relief='groove')
        self.settings = load()
        self.changed = changed
        self.toggle_spectrogram = toggle_spectrogram
        self.mode = None
        self.vars = {key: tk.BooleanVar(master=self, value=self.settings[key]) for key in ('nb', 'nr', 'anf', 'spectrogram')}
        self.level = tk.DoubleVar(master=self, value=self.settings['nr_level'])
        menu = tk.Menu(self, tearoff=False)
        menu.add_checkbutton(label='NB – wygaszanie impulsów (trzaski, zapłon)', variable=self.vars['nb'], command=self.apply)
        menu.add_checkbutton(label='NR – redukcja szumu', variable=self.vars['nr'], command=self.apply)
        strength = tk.Menu(menu, tearoff=False)
        for label, value in LEVELS:
            strength.add_radiobutton(label=label, value=value, variable=self.level, command=self.apply)
        menu.add_cascade(label='Siła NR', menu=strength)
        menu.add_checkbutton(label='ANF – automatyczny filtr wycinający (gwizdy nośnych, AM/SSB)', variable=self.vars['anf'], command=self.apply)
        menu.add_separator()
        menu.add_checkbutton(label='Spektrogram dźwięku', variable=self.vars['spectrogram'], command=self.apply)
        menu.add_separator()
        menu.add_command(label='Wyłącz wszystkie', command=self.clear)
        self.menu = menu
        self.bind('<Button-1>', lambda event: self.open_menu())
        self.bind('<Return>', lambda event: self.open_menu())
        self.refresh()

    def open_menu(self):
        self.menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())

    def apply(self):
        for key, var in self.vars.items():
            self.settings[key] = bool(var.get())
        self.settings['nr_level'] = float(self.level.get())
        save(self.settings)
        self.refresh()
        self.changed(self.dsp())
        if self.toggle_spectrogram:
            self.toggle_spectrogram(self.settings['spectrogram'])

    def clear(self):
        for key in ('nb', 'nr', 'anf'):
            self.vars[key].set(False)
        self.apply()

    def dsp(self):
        return {key: self.settings[key] for key in ('nb', 'nr', 'anf', 'nr_level')}

    def set_mode(self, mode):
        if mode != self.mode:
            self.mode = mode
            self.refresh()

    def refresh(self):
        text = summary(self.settings, self.mode)
        # Lit while a filter is really working in this mode (UX53-r36).
        self.configure(text=text, style='Open.TLabel' if text.startswith('DSP:') else 'TLabel')


def colors(values):
    """dB rows -> RGB: dark blue, blue, cyan, yellow, white (own ramp)."""
    stops = np.array([0, .3, .55, .8, 1.])
    ramp = np.array([[8, 12, 30], [20, 60, 170], [30, 190, 210], [250, 220, 60], [255, 255, 255]], dtype=float)
    out = np.empty(values.shape + (3,), dtype=np.uint8)
    for channel in range(3):
        out[..., channel] = np.interp(values, stops, ramp[:, channel])
    return out


class AudioSpectrogram(ttk.Frame):
    """Scrolling audio waterfall 0..4 kHz of what you actually hear (after NR / ANF)."""

    TOP = 4000

    def __init__(self, parent, height=70, history=120):
        super().__init__(parent)
        self.height = height
        self.history = history
        self.rows = None
        self.floor = None
        self.photo = None
        self.canvas = tk.Canvas(self, height=height + 14, highlightthickness=0, bd=0, background='#080c1e')
        self.canvas.pack(fill='x')
        self.canvas.bind('<Configure>', lambda event: self.draw())
        self.caption = tk.StringVar(master=self, value='Spektrogram dźwięku 0–4 kHz · czeka na dźwięk')
        ttk.Label(self, textvariable=self.caption, style='MainMuted.TLabel').pack(anchor='w')

    def feed(self, rows):
        if not rows:
            return
        block = np.asarray(rows, dtype=np.float32)
        if self.rows is None or self.rows.shape[1] != block.shape[1]:
            self.rows = np.full((self.history, block.shape[1]), -140, dtype=np.float32)
        self.rows = np.vstack([block[::-1], self.rows])[:self.history]
        level = float(np.percentile(block, 20))
        self.floor = level if self.floor is None else .9 * self.floor + .1 * level
        peak = int(np.argmax(block[-1]))
        self.caption.set(f'Spektrogram dźwięku 0–4 kHz · najsilniej ok. {peak * 48000 / 1024:.0f} Hz')
        self.draw()

    def clear(self):
        self.rows = None
        self.floor = None
        self.caption.set('Spektrogram dźwięku 0–4 kHz · czeka na dźwięk')
        self.draw()

    def draw(self):
        canvas = self.canvas
        width = max(50, canvas.winfo_width())
        canvas.delete('all')
        if self.rows is not None:
            from PIL import Image, ImageTk
            low = (self.floor if self.floor is not None else -100) - 3
            values = np.clip((self.rows - low) / 45, 0, 1)
            image = Image.fromarray(colors(values), 'RGB').resize((width, self.height), Image.Resampling.BILINEAR)
            self.photo = ImageTk.PhotoImage(image, master=canvas)
            canvas.create_image(0, 0, image=self.photo, anchor='nw')
        for khz in range(0, 5):
            x = min(width - 2, khz * 1000 / self.TOP * width)
            canvas.create_line(x, self.height, x, self.height + 4, fill='#8a93b8')
            canvas.create_text(min(max(x, 8), width - 14), self.height + 9, text=f'{khz} kHz' if khz else '0',
                               fill='#8a93b8', font=('Segoe UI', 7))
