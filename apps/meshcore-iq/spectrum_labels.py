"""'Podpisy ▾' in the Radio view (UX53-r31): which known frequencies are named on the spectrum.

Every category can be hidden; repeaters and FM transmitters are shown only near "Moja lokalizacja"
(they are spread all over Poland and would cover the spectrum).
"""
import json
import tkinter as tk
from tkinter import ttk

from band_tree import CATEGORIES, LOCATED, category

RADII = (('25 km', 25), ('50 km', 50), ('100 km', 100), ('150 km', 150))
DEFAULTS = dict(hidden=[], radius=50)


def load():
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        value = data.get('spectrum_labels', {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        value = {}
    value = value if isinstance(value, dict) else {}
    out = dict(DEFAULTS)
    if isinstance(value.get('hidden'), list):
        out['hidden'] = [v for v in value['hidden'] if isinstance(v, str)]
    if isinstance(value.get('radius'), (int, float)) and 5 <= value['radius'] <= 500:
        out['radius'] = value['radius']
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
        data['spectrum_labels'] = dict(hidden=list(settings['hidden']), radius=settings['radius'])
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.labels.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


def visible(rows, settings=None, home=None):
    """Rows to name on the spectrum: categories not hidden; repeaters and FM only near home."""
    import station_data
    settings = settings or load()
    hidden = set(settings['hidden'])
    out = []
    for row in rows:
        if category(row['group']) in hidden:
            continue
        if row['group'] in LOCATED:
            if home is None or not station_data.near(row, home, settings['radius']):
                continue
        out.append(row)
    return out


class LabelMenu(ttk.Label):
    """Compact clickable label (same height as the row) with the label menu."""

    def __init__(self, parent, shown_var, changed, ask_home=None):
        super().__init__(parent, text='Podpisy ▾', cursor='hand2', padding=(6, 0), relief='groove')
        self.settings = load()
        self.changed = changed
        self.shown = shown_var
        self.ask_home = ask_home
        self.vars = {}
        self.radius = tk.IntVar(master=self, value=self.settings['radius'])
        menu = tk.Menu(self, tearoff=False)
        menu.add_checkbutton(label='Pokaż podpisy znanych częstotliwości', variable=shown_var, command=self.apply)
        menu.add_separator()
        for name, _ in CATEGORIES:
            var = tk.BooleanVar(master=self, value=name not in self.settings['hidden'])
            self.vars[name] = var
            menu.add_checkbutton(label=name, variable=var, command=self.apply)
        menu.add_separator()
        near = tk.Menu(menu, tearoff=False)
        for label, value in RADII:
            near.add_radiobutton(label=label, value=value, variable=self.radius, command=self.apply)
        menu.add_cascade(label='Przemienniki i radio UKF w promieniu', menu=near)
        if ask_home:
            menu.add_command(label='Moja lokalizacja…', command=ask_home)
        menu.add_separator()
        menu.add_command(label='Pokaż wszystkie kategorie', command=lambda: self.set_all(True))
        menu.add_command(label='Ukryj wszystkie kategorie', command=lambda: self.set_all(False))
        self.menu = menu
        self.bind('<Button-1>', lambda event: self.open_menu())
        self.refresh()

    def open_menu(self):
        self.menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())

    def set_all(self, value):
        for var in self.vars.values():
            var.set(value)
        self.apply()

    def apply(self):
        self.settings['hidden'] = [name for name, var in self.vars.items() if not var.get()]
        self.settings['radius'] = int(self.radius.get())
        save(self.settings)
        self.refresh()
        self.changed()

    def refresh(self):
        off = not self.shown.get()
        hidden = len(self.settings['hidden'])
        text = 'Podpisy: wył.' if off else 'Podpisy' + (f' (−{hidden})' if hidden else '')
        self.configure(text=text + ' ▾')
