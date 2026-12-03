"""Input level instruments for local receiver samples."""
import math
from tkinter import ttk

from PIL import Image, ImageDraw, ImageFont, ImageTk

from receiver_health import CLIPPING_WARNING_PERCENT
from ui_theme import LIGHT, palette, is_transceiver


LIGHT_METER = dict(case='#cce7e7', rim='#6e999d', face=LIGHT['raised'],
                   bevel='#a6c8ca', shine='#ffffff', scale='#4c7178',
                   text=LIGHT['text'], muted=LIGHT['muted'], pivot='#83b8bb',
                   normal=LIGHT['accent'], near='#906013', clip='#ac3735')
DARK_METER = dict(case='#15242c', rim='#789098', face='#0c181f',
                  bevel='#30454e', shine='#425763', scale='#c2d3d7',
                  text='#dce9ed', muted='#a8c2c9', pivot='#a9c1c8',
                  normal='#8af0e0', near='#e8b557', clip='#ff8274')


# Transceiver S-meter: amber face like a radio front panel.
XCVR_METER = dict(case='#7a5207', rim='#5c3d05', face='#f3d79a', bevel='#c9a457', shine='#fbe9c2',
                  scale='#2a1c00', text='#2a1c00', muted='#6b4a10', pivot='#1a1a1a',
                  normal='#1a1a1a', near='#1a1a1a', clip='#c0392b', over='#c0392b')
S9_DBM = -73.0
DEFAULT_CAL = -70.0   # dBFS in the channel + this = dBm; set exactly with "Ustaw S9"


def s_fraction(dbm):
    """Needle position 0..1: S0..S9 on 60% of the arc, S9..S9+60 dB on the rest."""
    if dbm <= S9_DBM:
        return max(0., (dbm - (S9_DBM - 54)) / 54 * .6)
    return min(1., .6 + (dbm - S9_DBM) / 60 * .4)


def s_label(dbm):
    if dbm is None:
        return 'S — · — dBm'
    if dbm <= S9_DBM:
        units = max(0, min(9, round(9 + (dbm - S9_DBM) / 6)))
        text = f'S{units}'
    else:
        text = f'S9+{round(dbm - S9_DBM)}'
    return f'{text} · {dbm:.0f} dBm'.replace('-', '−')


def load_cal():
    import json, preferences
    try:
        value = json.loads(preferences.path().read_text(encoding='utf-8')).get('smeter_cal')
        return float(value) if isinstance(value, (int, float)) else DEFAULT_CAL
    except (OSError, ValueError, AttributeError):
        return DEFAULT_CAL


def save_cal(value):
    import json, preferences
    target = preferences.path()
    try:
        try:
            data = json.loads(target.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        if value is None:
            data.pop('smeter_cal', None)
        else:
            data['smeter_cal'] = round(float(value), 1)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.smeter.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


LAMP_COLORS = {
    'idle': ('#7a8c91', '#38474d'),
    'normal': ('#8ef0be', '#168350'),
    'near': ('#ffe5a0', '#b77515'),
    'clip': ('#ffb1a6', '#b52926'),
}


def lamp_image(widget, state, colors):
    from PIL import ImageColor

    size = max(18, round(widget.winfo_fpixels('15p')))
    image = Image.new('RGBA', (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, 62, 62), radius=8, fill=colors['case'], outline=colors['rim'], width=2)
    draw.rounded_rectangle((5, 5, 58, 58), radius=5, fill=colors['face'])
    light, shade = map(ImageColor.getrgb, LAMP_COLORS[state])
    for y in range(9, 55):
        blend = (y - 9) / 45
        color = tuple(round(a + (b - a) * blend) for a, b in zip(light, shade))
        draw.line((9, y, 54, y), fill=color)
    draw.line((10, 10, 53, 10), fill=(*light, 255), width=2)
    draw.line((10, 54, 53, 54), fill=colors['bevel'], width=2)
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=widget)


class LevelMeter(ttk.Frame):
    def __init__(self, parent, monitor):
        super().__init__(parent, style='Instrument.TFrame', padding=(7, 3))
        self.monitor = monitor
        self.images = {}
        self.previous = None
        self.lamp = ttk.Label(self, style='Instrument.TLabel')
        self.lamp.grid(row=0, column=0, rowspan=2, padx=(0, 7))
        self.caption = ttk.Label(self, style='InstrumentHeading.TLabel', width=23)
        self.caption.grid(row=0, column=1, sticky='w')
        self.detail = ttk.Label(self, style='InstrumentDetail.TLabel')
        self.detail.grid(row=1, column=1, sticky='w')
        self.display(None)
        self.timer = self.after(150, self.refresh)

    def refresh(self):
        if self.winfo_ismapped():
            self.display(self.monitor.level_measurement())
        self.timer = self.after(150, self.refresh)

    def display(self, measurement):
        if measurement is None:
            state, title, detail = 'idle', 'Poziom wejścia', 'Brak pomiaru'
        else:
            _, peak, clipped = measurement
            if clipped >= CLIPPING_WARNING_PERCENT:
                state, title = 'clip', 'Możliwe przesterowanie'
            elif clipped > 0 or peak >= -3:
                state, title = 'near', 'Blisko granicy skali'
            else:
                state, title = 'normal', 'Poziom wejścia'
            percent = '<0,01' if 0 < clipped < .01 else f'{clipped:.2f}'.replace('.', ',')
            detail = f'{peak:.1f} dBFS · {percent}% przy granicy'.replace('.', ',')

        light = palette() is LIGHT
        key = light, state
        if (key, detail) == self.previous:
            return
        if key not in self.images:
            self.images[key] = lamp_image(self, state, LIGHT_METER if light else DARK_METER)
        self.lamp.configure(image=self.images[key])
        self.caption.configure(text=title)
        self.detail.configure(text=detail)
        self.previous = key, detail

    def destroy(self):
        self.after_cancel(self.timer)
        super().destroy()


class SpectrumMeter:
    """Canvas dial for the receiver input peak, separate from the FFT scale."""

    width = 168
    height = 72
    pivot = (84, 63)

    @staticmethod
    def angle(level):
        return 215 + (min(0, max(-60, level)) + 60) * 110 / 60

    @classmethod
    def point(cls, angle, radius):
        radians = math.radians(angle)
        return cls.pivot[0] + radius * math.cos(radians), cls.pivot[1] + radius * math.sin(radians)

    def __init__(self, canvas, monitor):
        self.canvas = canvas
        self.monitor = monitor
        self.faces = {}
        self.items = ()
        self.last_peak = None
        self.channel_db = None      # signal in the tuned channel (dBFS), set by the spectrum
        self.cal = load_cal()
        self.origin = None
        self.timer = canvas.after(150, self.refresh)
        canvas.bind('<Destroy>', self.close, add='+')
        canvas.bind('<Button-3>', self.menu, add='+')

    @property
    def s_mode(self):
        return is_transceiver()

    def contains(self, x, y):
        if not self.items or self.origin is None:
            return False
        ox, oy = self.origin
        return ox <= x <= ox + self.width and oy <= y <= oy + self.height

    def signal_dbm(self):
        return None if self.channel_db is None else self.channel_db + self.cal

    def set_s9(self):
        """Calibrate: the signal now in the channel reads S9 (−73 dBm)."""
        if self.channel_db is not None:
            self.cal = S9_DBM - self.channel_db
            save_cal(self.cal)
            self.last_peak = object()

    def reset_cal(self):
        self.cal = DEFAULT_CAL
        save_cal(None)
        self.last_peak = object()

    def menu(self, event):
        import tkinter as tk
        if not self.s_mode or not self.contains(event.x, event.y):
            return
        menu = tk.Menu(self.canvas, tearoff=0)
        menu.add_command(label='Ustaw S9 na bieżący sygnał', command=self.set_s9,
                         state='normal' if self.channel_db is not None else 'disabled')
        menu.add_command(label='Kalibracja domyślna', command=self.reset_cal)
        menu.add_separator()
        menu.add_command(label='S-metr orientacyjny: odbiornik SDR nie mierzy dBm bez kalibracji', state='disabled')
        menu.tk_popup(event.x_root, event.y_root)

    def close(self, _event):
        self.canvas.after_cancel(self.timer)

    def make_s_face(self, colors):
        """Analog S-meter: S1..S9 in black, +20..+60 dB in red."""
        scale = 3
        width, height = self.width * scale, self.height * scale
        image = Image.new('RGBA', (width, height))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((0, 0, width-1, height-1), radius=6*scale, fill=colors['case'], outline=colors['rim'], width=scale)
        draw.rounded_rectangle((2*scale, 2*scale, width-1-2*scale, height-1-2*scale), radius=4*scale,
                               fill=colors['face'], outline=colors['bevel'], width=scale)

        def pixels(point):
            return tuple(round(value * scale) for value in point)

        cx, cy = self.pivot
        radius = 58
        bounds = pixels((cx-radius, cy-radius, cx+radius, cy+radius))
        a0, a9, a1 = self.s_angle(0), self.s_angle(.6), self.s_angle(1)
        draw.arc(bounds, a0, a9, fill=colors['scale'], width=scale)
        draw.arc(bounds, a9, a1, fill=colors['over'], width=3*scale)
        font = ImageFont.load_default(size=9*scale)
        for unit in range(1, 10):
            fraction = unit / 9 * .6
            angle = self.s_angle(fraction)
            draw.line((*pixels(self.point(angle, 51 if unit % 2 else 54)), *pixels(self.point(angle, 58))), fill=colors['scale'], width=scale)
            if unit % 2:
                draw.text(pixels(self.point(angle, 44)), str(unit), font=font, anchor='mm', fill=colors['text'])
        for over in (20, 40, 60):
            angle = self.s_angle(.6 + over / 60 * .4)
            draw.line((*pixels(self.point(angle, 51)), *pixels(self.point(angle, 58))), fill=colors['over'], width=scale)
            draw.text(pixels(self.point(angle, 43)), f'+{over}', font=font, anchor='mm', fill=colors['over'])
        draw.text(pixels((157, 60)), 'S', font=font, anchor='rm', fill=colors['muted'])
        return ImageTk.PhotoImage(image.resize((self.width, self.height), Image.Resampling.LANCZOS), master=self.canvas)

    @staticmethod
    def s_angle(fraction):
        return 215 + fraction * 110

    def make_face(self, colors):
        scale = 3
        width, height = self.width * scale, self.height * scale
        image = Image.new('RGBA', (width, height))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((0, 0, width-1, height-1), radius=6*scale,
                               fill=colors['case'], outline=colors['rim'], width=scale)
        draw.rounded_rectangle((2*scale, 2*scale, width-1-2*scale, height-1-2*scale),
                               radius=4*scale, fill=colors['face'], outline=colors['bevel'], width=scale)
        draw.line((8*scale, 3*scale, width-8*scale, 3*scale), fill=colors['shine'], width=scale)

        def pixels(point):
            return tuple(round(value * scale) for value in point)

        cx, cy = self.pivot
        radius = 58
        bounds = pixels((cx-radius, cy-radius, cx+radius, cy+radius))
        for low, high, state in ((-60, -12, 'normal'), (-12, -3, 'near'), (-3, 0, 'clip')):
            draw.arc(bounds, self.angle(low), self.angle(high), fill=colors[state], width=2*scale)
        major = (-60, -40, -20, -10, 0)
        for level in range(-60, 1, 5):
            angle = self.angle(level)
            inner = 51 if level in major else 55
            draw.line((*pixels(self.point(angle, inner)), *pixels(self.point(angle, 58))),
                      fill=colors['scale'], width=scale)
        font = ImageFont.load_default(size=9*scale)
        for level in major:
            draw.text(pixels(self.point(self.angle(level), 44)), str(level), font=font,
                      anchor='mm', fill=colors['text'])
        draw.text(pixels((157, 60)), 'SZCZYT', font=font, anchor='rm', fill=colors['muted'])
        return ImageTk.PhotoImage(image.resize((self.width, self.height), Image.Resampling.LANCZOS),
                                  master=self.canvas)

    def draw(self, right, top, bottom):
        self.items = ()
        if self.canvas.winfo_width() < 720 or bottom-top < self.height+18:
            return
        light = palette() is LIGHT
        s_mode = self.s_mode
        self.colors = XCVR_METER if s_mode else LIGHT_METER if light else DARK_METER
        key = 's' if s_mode else light
        if key not in self.faces:
            self.faces[key] = self.make_s_face(self.colors) if s_mode else self.make_face(self.colors)
        x, y = right-self.width-9, top+15
        self.origin = x, y
        c = self.canvas
        c.create_image(x, y, image=self.faces[key], anchor='nw', tags='s-meter')
        needle = c.create_line(0, 0, 0, 0, width=2)
        cx, cy = x+self.pivot[0], y+self.pivot[1]
        c.create_oval(cx-3, cy-3, cx+3, cy+3, fill=self.colors['pivot'], outline=self.colors['rim'])
        value = c.create_text(x+12, y+60, anchor='w', fill=self.colors['text'], font=('TkDefaultFont', 8))
        self.items = needle, value
        self.update(self.peak())

    def peak(self):
        measurement = self.monitor.level_measurement()
        return measurement[1] if measurement is not None else None

    def update(self, peak):
        self.last_peak = peak
        x, y = self.origin
        needle, value = self.items
        if self.s_mode:
            dbm = self.signal_dbm()
            tip_x, tip_y = self.point(self.s_angle(s_fraction(dbm) if dbm is not None else 0), 55)
            self.canvas.coords(needle, x+self.pivot[0], y+self.pivot[1], x+tip_x, y+tip_y)
            self.canvas.itemconfigure(needle, fill=self.colors['normal'])
            self.canvas.itemconfigure(value, text=s_label(dbm))
            return
        tip_x, tip_y = self.point(self.angle(peak if peak is not None else -60), 55)
        self.canvas.coords(needle, x+self.pivot[0], y+self.pivot[1], x+tip_x, y+tip_y)
        state = 'muted'
        if peak is not None:
            state = 'clip' if peak >= -3 else 'near' if peak >= -12 else 'normal'
        self.canvas.itemconfigure(needle, fill=self.colors[state])
        self.canvas.itemconfigure(value, text='— dBFS' if peak is None else f'{peak:.1f} dBFS'.replace('.', ','))

    def refresh(self):
        if self.items and self.canvas.winfo_ismapped():
            peak = self.signal_dbm() if self.s_mode else self.peak()
            if peak != self.last_peak:
                self.update(peak)
        self.timer = self.canvas.after(150, self.refresh)
