"""Presentation-only filters and frozen conversation view; reception continues."""
import tkinter as tk
import json
from tkinter import ttk


class FrameFilters(ttk.Frame):
    ALL = 'Wszystkie'

    def __init__(self, parent, tree, records):
        super().__init__(parent)
        self.tree, self.records = tree, records
        self.channel = tk.StringVar(value=self.ALL)
        self.network = tk.StringVar(value=self.ALL)  # quick switch on the table header (UX53-r33)
        self.networks = set()
        self.on_networks = None
        self.on_apply = None  # split tables follow the filtered rows
        self.kind = tk.StringVar(value=self.ALL)
        self.search=tk.StringVar();self.confidence=tk.StringVar(value=self.ALL);self.route_only=tk.BooleanVar(value=False);self.search_job=None
        self.channels, self.kinds = set(), set()
        self.info = tk.StringVar()
        bar=ttk.Frame(self);bar.pack(fill='x')
        ttk.Label(bar, text='Kanał:').pack(side='left')
        self.channel_box = ttk.Combobox(bar, textvariable=self.channel, values=[self.ALL], state='readonly', width=20)
        self.channel_box.pack(side='left', padx=6)
        ttk.Label(bar, text='Typ:').pack(side='left')
        self.kind_box = ttk.Combobox(bar, textvariable=self.kind, values=[self.ALL], state='readonly', width=20)
        self.kind_box.pack(side='left', padx=6)
        ttk.Button(bar, text='Wyczyść filtry', command=self.reset).pack(side='left')
        ttk.Label(bar, textvariable=self.info).pack(side='right')
        self.channel.trace_add('write', lambda *_: self.apply())
        self.kind.trace_add('write', lambda *_: self.apply())
        self.network.trace_add('write', lambda *_: self.apply())
        row=ttk.Frame(self);row.pack(side='bottom',fill='x',pady=3)
        ttk.Label(row,text='Szukaj:').pack(side='left')
        ttk.Entry(row,textvariable=self.search,width=28).pack(side='left',padx=6,fill='x',expand=True)
        ttk.Combobox(row,textvariable=self.confidence,values=[self.ALL,'Zweryfikowane','Pozostałe'],state='readonly',width=16).pack(side='left',padx=6)
        ttk.Checkbutton(row,text='Ze ścieżką',variable=self.route_only).pack(side='left')
        self.search.trace_add('write',lambda *_:self.schedule_search())
        self.confidence.trace_add('write',lambda *_:self.apply());self.route_only.trace_add('write',lambda *_:self.apply())
        self.update_choices()

    @staticmethod
    def fields(record):
        return str(record.get('mc_channel') or record.get('chan') or 'Bez rozpoznanego kanału'), str(record.get('mc_type') or record.get('proto') or 'Nieznany')

    def matches(self, record):
        channel, kind = self.fields(record)
        if self.network.get() != self.ALL:
            from chat_columns import network_of
            if network_of(record) != self.network.get(): return False
        from route_panel import hops
        verified=record.get('confidence')=='verified'
        query=self.search.get().strip().casefold()
        text=json.dumps(record,ensure_ascii=False,default=str).casefold() if query else ''
        return (self.channel.get() in (self.ALL, channel) and self.kind.get() in (self.ALL, kind)
                and (self.confidence.get()==self.ALL or verified==(self.confidence.get()=='Zweryfikowane'))
                and (not self.route_only.get() or bool(hops(record)[0])) and all(word in text for word in query.split()))
    def schedule_search(self):
        if self.search_job is not None:self.after_cancel(self.search_job)
        self.search_job=self.after(150,self.apply)

    def added(self, row, record):
        channel, kind = self.fields(record)
        self.channels.add(channel)
        self.kinds.add(kind)
        from chat_columns import network_of
        self.networks.add(network_of(record))
        if not self.matches(record): self.tree.detach(row)

    def update_choices(self):
        self.channel_box.configure(values=[self.ALL]+sorted(self.channels))
        self.kind_box.configure(values=[self.ALL]+sorted(self.kinds))
        self.info.set(f'Widoczne: {len(self.tree.get_children())} / {len(self.records)}')
        if self.on_networks: self.on_networks(self.networks)

    def apply(self):
        if self.search_job is not None:self.after_cancel(self.search_job)
        self.search_job=None
        selection = self.tree.selection()
        index = 0
        for row, record in reversed(list(self.records.items())):
            if self.matches(record):
                self.tree.move(row, '', index)
                index += 1
            else:
                self.tree.detach(row)
                if row in selection: self.tree.selection_remove(row)
        self.update_choices()
        if self.on_apply: self.on_apply()

    def reset(self):
        self.search.set('');self.confidence.set(self.ALL);self.route_only.set(False)
        self.channel.set(self.ALL)
        self.kind.set(self.ALL)
        self.network.set(self.ALL)

    def clear(self):
        # Detached rows are absent from get_children(), but still exist in Tk.
        self.reset()
        for row in self.records:
            if self.tree.exists(row): self.tree.delete(row)
        self.channels.clear()
        self.kinds.clear()
        self.networks.clear()


class ChatFollow(ttk.Frame):
    def __init__(self, parent, text, resume):
        super().__init__(parent)
        self.text, self.resume = text, resume
        self.paused = False
        self.pending = 0
        self.info = tk.StringVar(value='Na żywo')
        self.pause_button = ttk.Button(self, text='Pauza widoku', command=self.pause)
        self.pause_button.pack(side='left')
        self.latest_button = ttk.Button(self, text='Najnowsze', command=self.latest, state='disabled')
        self.latest_button.pack(side='left', padx=6)
        ttk.Label(self, textvariable=self.info,style='MainMuted.TLabel').pack(side='left', padx=4)
        self.views = lambda: [self.text]  # several texts when networks have own columns
        self.watch(text)

    def watch(self, text):
        for event in ('<MouseWheel>', '<Button-4>', '<Button-5>', '<KeyRelease-Up>', '<KeyRelease-Prior>'):
            text.bind(event, lambda e, t=text: t.after_idle(lambda: self.scrolled(t)), add='+')

    def scrolled(self, text=None):
        text = text or self.text
        if text.winfo_exists() and text.yview()[0] > .02: self.pause()

    def scroll(self, *args):
        self.text.yview(*args)
        self.scrolled()

    def pause(self):
        self.paused = True
        self.pause_button.state(['disabled'])
        self.latest_button.state(['!disabled'])
        self.show_status()

    def received(self):
        if self.paused:
            self.pending += 1
            self.show_status()

    def show_status(self):
        self.info.set(f'Pauza · nowe odbiory: {self.pending}' if self.paused else 'Na żywo')

    def latest(self):
        self.paused = False
        self.pending = 0
        self.pause_button.state(['!disabled'])
        self.latest_button.state(['disabled'])
        self.resume()
        for text in self.views():
            if text.winfo_exists(): text.yview_moveto(0)
        self.show_status()
