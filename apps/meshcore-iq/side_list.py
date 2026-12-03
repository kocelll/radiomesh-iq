"""Left-hand choice list shared by the module windows (Sieci / APRS, Lotnictwo).

The Radio window shows its bands on the left; the other windows use the same kind of
list so that what can be received is visible at once instead of hidden in combo boxes.

groups: [(title, [(key, label) | (subtitle, [(key, label), ...]), ...], open)]
Picking a row calls on_pick(key). mark(key) highlights a row without calling on_pick.
"""
import tkinter as tk
from tkinter import ttk


class SideList(ttk.Frame):
    def __init__(self, parent, title, groups, on_pick, width=250, hint=''):
        super().__init__(parent, padding=(0, 0, 6, 0))
        self.on_pick = on_pick
        self.keys = {}
        self.items = {}
        self.ignore = None
        top = ttk.Frame(self)
        top.pack(fill='x')
        ttk.Label(top, text=title, font=('Segoe UI', 10, 'bold')).pack(side='left', pady=(2, 2))
        ttk.Button(top, text='Zwiń', width=5, command=self.collapse).pack(side='right')
        if hint:
            ttk.Label(self, text=hint, style='MainMuted.TLabel', wraplength=width).pack(anchor='w', pady=(0, 4))
        body = ttk.Frame(self)
        body.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(body, show='tree', selectmode='browse', height=22)
        self.tree.column('#0', width=width, minwidth=width, stretch=True)
        scroll = ttk.Scrollbar(body, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.tree.pack(side='left', fill='both', expand=True)
        for group, entries, opened in groups:
            parent_item = self.tree.insert('', 'end', text=group, open=opened)
            self.fill(parent_item, entries)
        self.tree.bind('<<TreeviewSelect>>', self.picked)

    def fill(self, parent_item, entries):
        for entry in entries:
            first, second = entry
            if isinstance(second, (list, tuple)):
                sub = self.tree.insert(parent_item, 'end', text=first, open=False)
                self.fill(sub, second)
            else:
                item = self.tree.insert(parent_item, 'end', text=second)
                self.keys[item] = first
                self.items[first] = item

    def picked(self, event=None):
        selection = self.tree.selection()
        if not selection:
            return
        item = selection[0]
        if item == self.ignore:
            # Selection set by mark(): reflects the current setting, not a click.
            self.ignore = None
            return
        if item not in self.keys:
            # A group row: open / close it instead of picking.
            self.tree.item(item, open=not self.tree.item(item, 'open'))
            self.tree.selection_remove(item)
            return
        self.on_pick(self.keys[item])

    def mark(self, key):
        item = self.items.get(key)
        if item is None:
            if self.tree.selection():
                self.ignore = None
                self.tree.selection_remove(*self.tree.selection())
            return
        parent = self.tree.parent(item)
        while parent:
            self.tree.item(parent, open=True)
            parent = self.tree.parent(parent)
        if self.tree.selection() != (item,):
            self.ignore = item
            self.tree.selection_set(item)
        self.tree.see(item)

    def auto_hide(self, window, min_width=1150, blocked=lambda: False):
        """Hide the list in narrow windows so the workspace keeps at least half the width;
        the same choices stay available in the settings panel on the right."""
        self.auto_hidden = False
        self.pack_options = None

        def check(event=None):
            if event is not None and event.widget is not window:
                return
            if blocked():
                return
            width = window.winfo_width()
            if width <= 1:
                return
            if width < min_width and self.winfo_manager() == 'pack':
                info = self.pack_info()
                self.pack_options = {k: info[k] for k in ('side', 'fill', 'expand', 'padx', 'pady')}
                self.pack_options['in_'] = info['in']
                self.pack_forget()
                self.auto_hidden = True
            elif width >= min_width and self.auto_hidden:
                self.auto_hidden = False
                if self.pack_options is not None:
                    host = self.nametowidget(str(self.pack_options['in_']))
                    first = host.pack_slaves()
                    options = dict(self.pack_options)
                    if first:
                        options['before'] = first[0]
                    self.pack(**options)

        window.bind('<Configure>', check, add='+')
        self.after_idle(check)
        return check

    def collapse(self):
        for item in self.tree.get_children(''):
            self.tree.item(item, open=False)
