"""Separate message streams per network (UX53-r33).

When several networks are received together (e.g. MeshCore + Meshtastic
EU868), every network gets its own column with a header in the network's
colour.  "Osobno | Razem" switches back to one shared list; the choice is
kept in the preferences file.  Narrow windows stack the columns.
"""
import json
import tkinter as tk
from tkinter import ttk

ORDER = ('meshcore', 'meshtastic', 'meshcom', 'aprs')
LABELS = {'meshcore': 'MeshCore', 'meshtastic': 'Meshtastic', 'meshcom': 'MeshCom', 'aprs': 'APRS'}
# Header colours: readable with white text in every theme.
COLORS = {'meshcore': '#0b8f99', 'meshtastic': '#2e9d55', 'meshcom': '#c9741f', 'aprs': '#3b67c4'}
NARROW = 900
PREF_KEY = 'chat_split'
APART, TOGETHER = 'Osobno', 'Razem'

_mode = None
_listeners = []
instances = []  # for tests


def network_of(record):
    proto = str((record or {}).get('proto') or 'meshcore')
    return 'aprs' if proto in ('lora_aprs', 'aprs_afsk') else proto if proto in LABELS else 'meshcore'


def ordered(networks):
    networks = set(networks)
    return [n for n in ORDER if n in networks] + sorted(n for n in networks if n not in ORDER)


def label(network):
    return LABELS.get(network, str(network))


def color(network):
    return COLORS.get(network, '#6b7f88')


def tint(network, base, amount=None):
    """Row background: the network colour blended into the table background
    (stronger on dark themes so the band stays visible)."""
    def rgb(value):
        value = value.lstrip('#')
        return [int(value[i:i + 2], 16) for i in (0, 2, 4)]
    try:
        a, b = rgb(color(network)), rgb(base)
    except (ValueError, IndexError):
        return base
    if amount is None:
        amount = .30 if sum(b) < 3 * 128 else .20
    return '#' + ''.join(f'{round(y + (x - y) * amount):02x}' for x, y in zip(a, b))


def mode():
    """'Osobno' (default) or 'Razem'."""
    global _mode
    if _mode is None:
        _mode = APART
        try:
            import preferences
            data = json.loads(preferences.path().read_text(encoding='utf-8'))
            if isinstance(data, dict) and data.get(PREF_KEY) in (APART, TOGETHER):
                _mode = data[PREF_KEY]
        except (OSError, ValueError):
            pass
    return _mode


def set_mode(value):
    global _mode
    if value not in (APART, TOGETHER) or value == mode():
        return
    _mode = value
    try:
        import preferences
        target = preferences.path()
        try:
            data = json.loads(target.read_text(encoding='utf-8'))
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        data[PREF_KEY] = value
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.split.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass
    for listener in list(_listeners):
        try:
            listener()
        except tk.TclError:
            _listeners.remove(listener)


def listen(callback):
    _listeners.append(callback)


def reset_for_tests():
    global _mode
    _mode = None
    _listeners.clear()


class SplitSwitch(ttk.Frame):
    """Two-state segmented switch „Osobno | Razem”, shared by all views."""
    def __init__(self, parent):
        super().__init__(parent)
        self.var = tk.StringVar(value=mode())
        for value in (APART, TOGETHER):
            ttk.Radiobutton(self, text=value, value=value, variable=self.var, style='Toolbutton',
                            command=lambda: set_mode(self.var.get())).pack(side='left')
        listen(lambda: self.var.set(mode()))


class Header(tk.Frame):
    def __init__(self, parent, network):
        super().__init__(parent, background=color(network))
        self.network = network
        self.text = tk.StringVar(value='● ' + label(network))
        tk.Label(self, textvariable=self.text, background=color(network), foreground='#ffffff',
                 font=('Segoe UI', 10, 'bold'), anchor='w', padx=8, pady=3).pack(fill='x')

    def count(self, value):
        text = f'● {label(self.network)} · {value}'
        if self.text.get() != text:
            self.text.set(text)


class Columns:
    """Holds the shared list and one column per network.

    make_text(parent) must return a configured tk.Text; scrolled() is called
    when any column is scrolled by the user (pauses the live view).
    """
    def __init__(self, body, combined, combined_scroll, make_text, scrolled=None):
        self.body, self.combined, self.combined_scroll = body, combined, combined_scroll
        self.make_text, self.scrolled = make_text, scrolled
        self.columns = {}          # network -> (frame, header, text)
        self.shown = []            # networks currently laid out as columns
        self.narrow = False
        self.grid = ttk.Frame(body)   # columns use grid inside; body itself uses pack
        instances.append(self)
        body.bind('<Configure>', self._resized, add='+')

    def split(self, networks):
        return mode() == APART and len(set(networks)) >= 2

    def texts(self):
        return [self.columns[n][2] for n in self.shown] if self.shown else [self.combined]

    def all_texts(self):
        return [self.combined] + [text for _, _, text in self.columns.values()]

    def target(self, record):
        if not self.shown:
            return self.combined
        network = network_of(record)
        if network not in self.shown:
            self.add(network)
        return self.columns[network][2]

    def _column(self, network):
        if network not in self.columns:
            frame = tk.Frame(self.grid, highlightthickness=1, highlightbackground=color(network))
            header = Header(frame, network)
            header.pack(fill='x')
            inner = ttk.Frame(frame)
            inner.pack(fill='both', expand=True)
            text = self.make_text(inner)
            scroll = ttk.Scrollbar(inner, command=lambda *a, t=text: self._scroll(t, *a))
            scroll.pack(side='right', fill='y')
            text.configure(yscrollcommand=scroll.set)
            text.pack(fill='both', expand=True)
            self.columns[network] = (frame, header, text)
        return self.columns[network]

    def _scroll(self, text, *args):
        text.yview(*args)
        if self.scrolled:
            self.scrolled(text)

    def add(self, network):
        self._column(network)
        self.shown = ordered(set(self.shown) | {network})
        self._layout()

    def arrange(self, networks):
        """Lay out for these networks. Returns True when the set of text
        widgets changed, so the caller must render everything again."""
        before = list(self.shown)
        wanted = ordered(networks) if self.split(networks) else []
        if wanted == before:
            return False
        for network in wanted:
            self._column(network)
        if self.body.winfo_width() > 1:
            self.narrow = self.body.winfo_width() < NARROW
        self.shown = wanted
        self._layout()
        return True

    def _resized(self, event=None):
        narrow = self.body.winfo_width() < NARROW
        if narrow != self.narrow:
            self.narrow = narrow
            self._layout()

    def _layout(self):
        for frame, _, _ in self.columns.values():
            frame.grid_forget()
        grid = self.grid
        for index in range(len(ORDER) + 4):
            grid.columnconfigure(index, weight=0, uniform='')
            grid.rowconfigure(index, weight=0, uniform='')
        if not self.shown:
            if grid.winfo_manager():
                grid.pack_forget()
            if not self.combined.winfo_manager():
                self.combined_scroll.pack(side='right', fill='y')
                self.combined.pack(fill='both', expand=True)
            return
        if self.combined.winfo_manager():
            self.combined.pack_forget()
            self.combined_scroll.pack_forget()
        if not grid.winfo_manager():
            grid.pack(fill='both', expand=True)
        for index, network in enumerate(self.shown):
            frame = self.columns[network][0]
            if self.narrow:
                frame.grid(row=index, column=0, sticky='nsew', pady=(0 if index == 0 else 4, 0))
                grid.rowconfigure(index, weight=1, uniform='net')
                grid.columnconfigure(0, weight=1)
            else:
                frame.grid(row=0, column=index, sticky='nsew', padx=(0 if index == 0 else 6, 0))
                grid.columnconfigure(index, weight=1, uniform='net')
                grid.rowconfigure(0, weight=1)

    def counts(self, values):
        for network in self.shown:
            self.columns[network][1].count(values.get(network, 0))


class NetworkSwitch(ttk.Frame):
    """„Wszystkie | MeshCore | Meshtastic …” over a table; hidden for one network."""
    ALL = 'Wszystkie'

    def __init__(self, parent, variable, side='right'):
        super().__init__(parent)
        self.variable, self.side, self.current = variable, side, None

    def update(self, networks):
        networks = tuple(ordered(networks))
        if networks == self.current:
            return
        self.current = networks
        for child in self.winfo_children():
            child.destroy()
        if len(networks) < 2:
            if self.variable.get() != self.ALL:
                self.variable.set(self.ALL)
            if self.winfo_manager():
                self.pack_forget()
            return
        ttk.Radiobutton(self, text=self.ALL, value=self.ALL, variable=self.variable,
                        style='Toolbutton').pack(side='left')
        for network in networks:
            ttk.Radiobutton(self, text=label(network), value=network, variable=self.variable,
                            style='Toolbutton').pack(side='left')
        if not self.winfo_manager():
            self.pack(side=self.side, padx=8)


class TableColumns:
    """Per-network copies of a Treeview, side by side (UX53-r33).

    The original tree stays the single source of rows (filters, selection,
    previews keep working on it).  Copies use the same item ids; selecting in
    a copy selects the same row in the original.  sync() rebuilds the copies
    from the original's visible rows; call it after the original changes.
    """
    def __init__(self, master, holder, network_of_row, scope=lambda: (), single=lambda: False,
                 on_open=None, mutable=False, narrow=600, drop=('network',)):
        self.mutable = mutable
        self.narrow_width, self.drop = narrow, tuple(drop)  # tables need height: stack only when very narrow      # rows change after insert (node list) -> compare values
        self.master, self.holder = master, holder
        self.network_of_row, self.scope, self.single, self.on_open = network_of_row, scope, single, on_open
        self.hidden = []            # master + its scrollbars, as (widget, grid info)
        self.grid = ttk.Frame(holder)
        self.copies = {}            # network -> (frame, header, tree)
        self.shown = []
        self.narrow = False
        self.syncing = False
        self.pending = None
        master.bind('<<TreeviewSelect>>', lambda e: self._from_master(), add='+')
        holder.bind('<Configure>', self._resized, add='+')
        listen(self.sync)
        instances.append(self)

    # -- layout -----------------------------------------------------------
    def wanted(self):
        if mode() != APART or self.single():
            return []
        scope = set(self.scope())
        if len(scope) < 2:
            return []
        present = {self.network_of_row(row) for row in self.master.get_children()}
        return ordered(scope | {n for n in present if n})

    def _copy(self, network):
        if network in self.copies:
            return self.copies[network]
        m = self.master
        frame = tk.Frame(self.grid, highlightthickness=1, highlightbackground=color(network))
        header = Header(frame, network)
        header.pack(fill='x')
        inner = ttk.Frame(frame)
        inner.pack(fill='both', expand=True)
        tree = ttk.Treeview(inner, columns=m['columns'], show='headings', selectmode='browse', style=m.cget('style'))
        for column in m['columns']:
            heading = m.heading(column)
            tree.heading(column, text=heading.get('text', ''), anchor=heading.get('anchor', 'w'))
            info = m.column(column)
            tree.column(column, width=info['width'], minwidth=info['minwidth'], anchor=info['anchor'], stretch=False)
        for tag in m.tk.splitlist(m.tk.call(m._w, 'tag', 'names')):
            options = {k: v for k, v in m.tag_configure(tag).items() if k in ('foreground', 'background', 'font') and v}
            if options:
                tree.tag_configure(tag, **options)
        vertical = ttk.Scrollbar(inner, orient='vertical', command=tree.yview)
        horizontal = ttk.Scrollbar(inner, orient='horizontal', command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky='nsew'); vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        inner.rowconfigure(0, weight=1); inner.columnconfigure(0, weight=1)
        tree.bind('<<TreeviewSelect>>', lambda e, t=tree: self._from_copy(t), add='+')
        if self.on_open:
            tree.bind('<Double-1>', lambda e, t=tree: self._open(t, e), add='+')
        self.copies[network] = (frame, header, tree)
        return self.copies[network]

    def _open(self, tree, event):
        row = tree.identify_row(event.y)
        if row:
            self.on_open(row)

    def _resized(self, event=None):
        width = self.holder.winfo_width()
        narrow = width > 1 and width < self.narrow_width
        if narrow != self.narrow:
            self.narrow = narrow
            if self.shown:
                self._place()

    def _place(self):
        grid = self.grid
        for frame, _, _ in self.copies.values():
            frame.grid_forget()
        for index in range(len(ORDER) + 4):
            grid.columnconfigure(index, weight=0, uniform='')
            grid.rowconfigure(index, weight=0, uniform='')
        for index, network in enumerate(self.shown):
            frame = self.copies[network][0]
            if self.narrow:
                frame.grid(row=index, column=0, sticky='nsew', pady=(0 if index == 0 else 4, 0))
                grid.rowconfigure(index, weight=1, uniform='tab'); grid.columnconfigure(0, weight=1)
            else:
                frame.grid(row=0, column=index, sticky='nsew', padx=(0 if index == 0 else 6, 0))
                grid.columnconfigure(index, weight=1, uniform='tab'); grid.rowconfigure(0, weight=1)

    def _show(self, wanted):
        if wanted and not self.shown:
            self.hidden = [(w, w.grid_info()) for w in self.holder.grid_slaves() if w is not self.grid]
            for widget, _ in self.hidden:
                widget.grid_remove()
            self.grid.grid(row=0, column=0, columnspan=2, rowspan=2, sticky='nsew')
        elif not wanted and self.shown:
            self.grid.grid_remove()
            for widget, _ in self.hidden:
                widget.grid()
            self.hidden = []
        for network in wanted:
            self._copy(network)
        self.shown = wanted
        if self.holder.winfo_width() > 1:
            self.narrow = self.holder.winfo_width() < self.narrow_width
        if wanted:
            self._place()

    # -- content ----------------------------------------------------------
    def schedule(self):
        """Cheap to call after every change: one sync per idle moment."""
        if self.pending is None:
            try:
                self.pending = self.master.after(120, self._run)
            except tk.TclError:
                pass

    def _run(self):
        self.pending = None
        self.sync()

    def sync(self):
        try:
            if not self.master.winfo_exists():
                return
        except tk.TclError:
            return
        wanted = self.wanted()
        if wanted != self.shown:
            self._show(wanted)
        if not self.shown:
            return
        m = self.master
        display = tuple(c for c in (m['displaycolumns'] if m['displaycolumns'] != ('#all',) else m['columns'])
                        if c not in self.drop)
        rows = {n: [] for n in self.shown}
        for row in m.get_children():
            network = self.network_of_row(row)
            if network in rows:
                rows[network].append(row)
        selected = set(m.selection())
        self.syncing = True
        try:
            for network, items in rows.items():
                _, header, tree = self.copies[network]
                if tuple(tree['displaycolumns']) != tuple(display):
                    tree.configure(displaycolumns=display)
                current = list(tree.get_children())
                if current != items:
                    wanted_ids = set(items)
                    for old in current:
                        if old not in wanted_ids:
                            tree.delete(old)
                    for index, row in enumerate(items):
                        if not tree.exists(row):
                            item = m.item(row)
                            tree.insert('', index, iid=row, values=item['values'], tags=item['tags'])
                    if list(tree.get_children()) != items:
                        for index, row in enumerate(items):
                            tree.move(row, '', index)
                if self.mutable:
                    for row in items:
                        item = m.item(row)
                        if tree.item(row, 'values') != tuple(item['values']) or tree.item(row, 'tags') != item['tags']:
                            tree.item(row, values=item['values'], tags=item['tags'])
                keep = [row for row in items if row in selected]
                if tuple(tree.selection()) != tuple(keep):
                    tree.selection_set(keep)
                header.count(len(items))
        finally:
            self.syncing = False

    def _from_copy(self, tree):
        if self.syncing:
            return
        selection = tree.selection()
        if not selection:
            return
        self.syncing = True
        try:
            for _, _, other in self.copies.values():
                if other is not tree and other.selection():
                    other.selection_remove(other.selection())
        finally:
            self.syncing = False
        if tuple(self.master.selection()) != tuple(selection) and self.master.exists(selection[0]):
            self.master.selection_set(selection)
            self.master.focus(selection[0])

    def _from_master(self):
        if self.syncing or not self.shown:
            return
        selection = self.master.selection()
        self.syncing = True
        try:
            for _, _, tree in self.copies.values():
                keep = [row for row in selection if tree.exists(row)]
                if tuple(tree.selection()) != tuple(keep):
                    tree.selection_set(keep)
                if keep:
                    tree.see(keep[0])
        finally:
            self.syncing = False
