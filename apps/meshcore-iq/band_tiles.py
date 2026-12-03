"""Band tiles for the HF / VHF / UHF windows.

One row of group buttons (Krótkofalarskie, Radiofonia, Lotnicze, Inne) and
under it a tile for every band of the group, with its range underneath.
Each band remembers where you were in it (frequency and mode); amateur
bands open in their usual sideband, broadcast and aircraft bands in AM.
"""
import json
import re
import tkinter as tk
from tkinter import ttk

GROUPS = ('Krótkofalarskie', 'Radiofonia', 'Lotnicze', 'Inne')
SHORT = {'Radio UKF FM': 'UKF FM', 'Aircraft VHF AM': 'Lotnicze VHF', 'Aircraft UHF AM': 'Lotnicze UHF',
         'Radiosondy 400–406 MHz': 'Radiosondy', 'VHF 2 m': '2 m', 'UHF 70 cm': '70 cm', 'PMR446 NFM': 'PMR446'}


def group_of(name):
    if name.startswith('Radio ') or name == 'Radio UKF FM':
        return 'Radiofonia'
    if name.startswith('Aircraft'):
        return 'Lotnicze'
    if re.fullmatch(r'\d+ m', name) or name in ('VHF 2 m', 'UHF 70 cm'):
        return 'Krótkofalarskie'
    return 'Inne'


def short_name(name):
    if name in SHORT:
        return SHORT[name]
    return name.removeprefix('Radio KF ')


def range_text(low, high):
    if high < 30e6:
        return f'{low / 1e6:.3f}–{high / 1e6:.3f} MHz'.replace('.', ',')
    return f'{low / 1e6:g}–{high / 1e6:g} MHz'.replace('.', ',')


def default_mode(name, low, high):
    """The band's usual mode (Auto recognition may refine it per signal)."""
    if name == 'Radio UKF FM':
        return 'WFM'
    if name.startswith(('Radio', 'Aircraft')):
        return 'AM'
    if low >= 30e6:
        return 'NFM'
    return 'LSB' if high <= 10e6 and not 5351500 <= low <= 5366500 else 'USB'


def _tooltip(widget, text):
    """Band range on hover (kept off the tile to save height)."""
    tip = {}

    def show(event):
        if tip:
            return
        top = tk.Toplevel(widget)
        top.wm_overrideredirect(True)
        top.wm_geometry(f'+{event.x_root + 12}+{event.y_root + 12}')
        ttk.Label(top, text=text, padding=(6, 3), relief='solid').pack()
        tip['w'] = top

    def hide(_event):
        top = tip.pop('w', None)
        if top is not None:
            top.destroy()
    widget.bind('<Enter>', show, add='+')
    widget.bind('<Leave>', hide, add='+')
    widget.bind('<ButtonPress>', hide, add='+')


class Tiles(ttk.Frame):
    """Group buttons and band tiles; calls ``choose(name)`` when a tile is pressed."""

    def __init__(self, parent, ranges, current, choose, memory_var=None):
        super().__init__(parent)
        self.ranges = dict(ranges)
        self.choose = choose
        self.memory_var = memory_var
        self.current = current
        groups = [g for g in GROUPS if any(group_of(n) == g for n in self.ranges)]
        start = group_of(current) if current in self.ranges else (groups[0] if groups else GROUPS[0])
        self.group = tk.StringVar(value=start)
        # One compact row: group buttons, then the group's band tiles (they wrap if narrow).
        self.group_bar = ttk.Frame(self)
        self.group_bar.pack(side='left', anchor='n')
        self.group_buttons = {}
        if len(groups) > 1:
            for g in groups:
                b = ttk.Button(self.group_bar, text=g, command=lambda g=g: self.show(g))
                b.pack(side='left', padx=(0, 2))
                self.group_buttons[g] = b
        if self.group_buttons:
            ttk.Separator(self, orient='vertical').pack(side='left', fill='y', padx=6)
        self.area = ttk.Frame(self)
        self.area.pack(side='left', fill='x', expand=True)
        self.buttons = {}
        for name, (low, high) in self.ranges.items():
            b = ttk.Button(self.area, text=short_name(name), command=lambda n=name: self.press(n))
            _tooltip(b, f'{name}: {range_text(low, high)}')
            self.buttons[name] = b
        self.area.bind('<Configure>', lambda e: self.arrange())
        self.show(start)

    # ---- per-band memory (frequency and mode), stored with the window's preferences
    def memory(self):
        try:
            data = json.loads(self.memory_var.get()) if self.memory_var is not None else {}
            return data if isinstance(data, dict) else {}
        except (ValueError, tk.TclError):
            return {}

    def remember(self, name, dial, mode):
        if self.memory_var is None or name not in self.ranges:
            return
        low, high = self.ranges[name]
        if not low <= dial <= high:
            return
        data = self.memory()
        if mode == 'Auto':              # Auto is a switch for every band, not a band's mode
            mode = (data.get(name) or {}).get('mode')
        data[name] = {'dial': round(dial), 'mode': mode}
        self.memory_var.set(json.dumps(data, ensure_ascii=False))

    def recall(self, name):
        low, high = self.ranges[name]
        entry = self.memory().get(name) or {}
        dial = entry.get('dial')
        if not isinstance(dial, (int, float)) or not low <= dial <= high:
            dial = None
        return dial, entry.get('mode') or default_mode(name, low, high)

    # ---- view
    def show(self, group):
        self.group.set(group)
        for g, b in self.group_buttons.items():
            b.configure(style='MainStart.TButton' if g == group else 'TButton')
        self.arrange()

    def mark(self, name, follow=True):
        self.current = name
        if follow and name in self.ranges and group_of(name) != self.group.get():
            self.show(group_of(name))
        for n, b in self.buttons.items():
            b.configure(style='MainStart.TButton' if n == name else 'TButton')

    def arrange(self):
        visible = [b for n, b in self.buttons.items() if group_of(n) == self.group.get()]
        for b in self.buttons.values():
            b.grid_forget()
        width = max(1, self.area.winfo_width())
        tile = max((b.winfo_reqwidth() for b in visible), default=100) + 4
        columns = max(1, width // tile) if width > 1 else len(visible) or 1
        for i, b in enumerate(visible):
            b.grid(row=i // columns, column=i % columns, padx=1, pady=0, sticky='ew')
        self.mark(self.current, follow=False)

    def press(self, name):
        self.mark(name)
        self.choose(name)
