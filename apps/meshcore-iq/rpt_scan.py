"""Heard MeshCore and Meshtastic nodes from the persistent identity registry."""
from datetime import datetime
import time
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.font import Font
from ui_theme import palette, sender_color
from heard_nodes import network,name,role,position as has_position,LABELS,MT_ROLES,short_id,CALL_NETWORKS


def date(value):
    return datetime.fromtimestamp(value).strftime('%d.%m.%Y %H:%M:%S') if value else '—'


TILE_W,TILE_H=200,64


def ago(value,now=None):
    """Short Polish 'time since' label for a timestamp."""
    if not value:return 'nigdy'
    seconds=max(0,(now or time.time())-value)
    if seconds<60:return 'teraz'
    if seconds<3600:return f'{int(seconds//60)} min temu'
    if seconds<86400:return f'{int(seconds//3600)} h temu'
    return f'{int(seconds//86400)} d temu'


def freshness(value,now=None):
    """'ok' under 15 min, 'warn' under 2 h, otherwise 'idle'."""
    if not value:return 'idle'
    seconds=(now or time.time())-value
    return 'ok' if seconds<900 else 'warn' if seconds<7200 else 'idle'


class Panel(ttk.Frame):
    def __init__(self, parent, network, on_map=None):
        super().__init__(parent, padding=12)
        self.network = network
        self.on_map = on_map
        self.on_favorite = None
        self.on_registry_changed = None
        self.activity_records = None
        self.activity_markers = []
        header=ttk.Frame(self)
        header.pack(fill='x')
        ttk.Label(header,text='Usłyszane węzły',style='Title.TLabel').pack(side='left')
        self.clear_button=ttk.Button(header,text='Wyczyść bazę węzłów…',command=self.clear_registry)
        self.clear_button.pack(side='right')
        self.remove_button=ttk.Button(header,text='Usuń węzeł…',command=self.remove_node)
        self.remove_button.pack(side='right',padx=6)
        self.block_button=ttk.Button(header,text='Zablokuj węzeł…',command=lambda:self.remove_node(block=True))
        self.block_button.pack(side='right')
        bar = ttk.Frame(self)
        bar.pack(fill='x')
        ttk.Label(bar, text='Rodzaj:').pack(side='left')
        self.kind = tk.StringVar(value='Wszystkie')
        ttk.Combobox(bar, textvariable=self.kind, values=['Wszystkie', 'Stacje MeshCom', 'Stacje APRS', 'Repeatery', 'Companiony', 'Pozostałe',*MT_ROLES.values()], state='readonly', width=18).pack(side='left', padx=6)
        ttk.Label(bar, text='Szukaj nazwy / ID:').pack(side='left')
        self.search = tk.StringVar()
        ttk.Entry(bar, textvariable=self.search, width=24).pack(side='left', padx=6)
        self.map_button = ttk.Button(bar, text='Pokaż na mapie', command=self.show_map, style='MainStart.TButton')
        self.map_button.pack(side='right')
        actions=ttk.Frame(self)
        actions.pack(fill='x',pady=(4,0))
        self.favorites_only=tk.BooleanVar(value=False)
        ttk.Checkbutton(actions,text='Tylko ulubione',variable=self.favorites_only,command=self.refresh).pack(side='left')
        self.favorite_button=ttk.Button(actions,text='Dodaj do ulubionych',command=self.toggle_favorite)
        self.favorite_button.pack(side='left',padx=6)
        self.history_button = ttk.Button(actions, text='Historia RSSI / SNR', command=self.show_history)
        self.history_button.pack(side='left', padx=6)
        self.aprsfi_button=ttk.Button(actions,text='aprs.fi',command=self.open_aprs_fi)
        self.aprsfi_button.pack(side='left',padx=6)
        self.blocked_button=ttk.Button(actions,text='Zablokowane węzły…',command=self.show_blocked)
        self.blocked_button.pack(side='left',padx=6)
        self.status = tk.StringVar()
        ttk.Label(self, textvariable=self.status, style='MainMuted.TLabel').pack(anchor='w', pady=(6,4))
        # Pulse-style tiles: the most recently heard nodes at a glance.
        self.tile_fonts=(Font(root=self,family='Segoe UI',size=10,weight='bold'),Font(root=self,family='Segoe UI',size=9))
        self.tile_line=max(f.metrics('linespace') for f in self.tile_fonts)
        self.tile_h=12+3*self.tile_line+8
        self.tiles=tk.Canvas(self,height=self.tile_h+4,highlightthickness=0,bd=0)
        self.tiles.pack(fill='x',pady=(0,6))
        self.tile_entries=[]
        self.tiles.bind('<Configure>',lambda e:self.draw_tiles())
        self.tiles.bind('<Button-1>',self.tile_click)
        self.bind('<<RadioMeshThemeChanged>>',lambda e:self.draw_tiles(),add='+')
        self.winfo_toplevel().bind('<<RadioMeshThemeChanged>>',lambda e:self.draw_tiles(),add='+')
        self.after(30000,self.tick_tiles)
        views=ttk.Panedwindow(self,orient='vertical')
        views.pack(fill='both',expand=True)
        frame = ttk.Frame(views)
        views.add(frame,weight=4)
        details_page=ttk.Frame(views)
        views.add(details_page,weight=1)
        columns = ('name', 'network', 'role', 'id', 'gps', 'last', 'count')
        self.tree = ttk.Treeview(frame, columns=columns, displaycolumns=('name','network','role','gps','last','count','id'),
                                 show='headings', selectmode='browse', style='Mesh.Treeview')
        for col, title, width, minimum in (
            ('name','Nazwa węzła',270,120), ('network','Sieć',108,80), ('role','Rola',125,65),
            ('id','ID',90,76), ('gps','GPS',98,78), ('last','Ostatni odbiór',155,133),
            ('count','Odbiory',72,56),
        ):
            anchor='center' if col=='count' else 'w'
            self.tree.heading(col, text=title, anchor=anchor)
            self.tree.column(col, width=width, minwidth=minimum, stretch=False, anchor=anchor)
        self.tree.tag_configure('even',background=palette()['raised'])
        self.tree.tag_configure('odd',background=palette()['panel'])
        from chat_columns import ORDER,tint
        for net in ORDER:  # UX53-r33: colour band per network
            self.tree.tag_configure(f'{net}-even',background=tint(net,palette()['raised']))
            self.tree.tag_configure(f'{net}-odd',background=tint(net,palette()['panel']))
        self.tree.grid(row=0, column=0, sticky='nsew')
        vertical = ttk.Scrollbar(frame, orient='vertical', command=self.tree.yview)
        vertical.grid(row=0, column=1, sticky='ns')
        self.tree.configure(yscrollcommand=vertical.set)
        scroll = ttk.Scrollbar(frame, orient='horizontal', command=self.tree.xview)
        scroll.grid(row=1, column=0, sticky='ew')
        self.tree.configure(xscrollcommand=scroll.set)
        from table_layout import FitColumns
        self.column_layout=FitColumns(self.tree,heading_font=Font(root=self,family='Segoe UI',size=9,weight='bold'))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.tree.bind('<Double-1>', lambda e: self.show_map())
        self.tree.bind('<<TreeviewSelect>>', self.show_details)
        self.tree.bind('<<TreeviewSelect>>', lambda e:self.draw_tiles(),add='+')
        self.detail = tk.StringVar()
        self.detail_label = ttk.Label(details_page, textvariable=self.detail, wraplength=1050)
        self.detail_label.pack(fill='x', pady=8)
        self.activity = tk.StringVar()
        ttk.Label(details_page, textvariable=self.activity, wraplength=1050).pack(anchor='w')
        note=ttk.Label(details_page, style='MainMuted.TLabel', wraplength=1050, text=(
            'Lista i pozycje GPS zapisują się we wspólnej bazie mapy. Pakiety mogą docierać przez inne węzły. '
            'Odczyt Meshtastic z kluczem kanału nie uwierzytelnia nadawcy.'))
        note.pack(anchor='w')
        def wrap_details(event):
            for label in (self.detail_label,note):
                label.configure(wraplength=max(200,event.width-24))
        self.bind('<Configure>',wrap_details,add='+')
        from preferences import PaneLayout
        self.layout=PaneLayout(views,lower_grows=False)
        views.bind('<Configure>',lambda event:self.layout.apply('normal',[.70]))
        self.kind.trace_add('write', lambda *_: self.refresh())
        self.search.trace_add('write', lambda *_: self.refresh())
        self.refresh()

    def feed(self, record):
        if record.get('proto') in ('meshtastic','meshcom','lora_aprs','aprs_afsk') or (record.get('mc_type') == 'ADVERT' and record.get('confidence') == 'verified'):
            self.refresh()

    def clear_registry(self):
        if not self.network.registry:
            return
        parent=self.winfo_toplevel()
        if not messagebox.askyesno('Wyczyść bazę węzłów',
                                   'Usunąć zapisane węzły MeshCore i Meshtastic wraz z ich pozycjami GPS?\n\n'
                                   'Nowe odbiory mogą ponownie dodać węzły do bazy. Lista blokad pozostanie.',
                                   default='no',parent=parent):
            return
        if not self.network.clear_registry():
            messagebox.showerror('Wyczyść bazę węzłów',self.network.cache_error,parent=parent)
            return
        self.refresh()
        if self.on_registry_changed:self.on_registry_changed()

    def remove_node(self,block=False):
        selected = self.tree.selection()
        key = selected[0] if selected else None
        info = self.network.registry.get(key)
        if info is None:
            return
        parent = self.winfo_toplevel()
        title='Usuń i zablokuj węzeł' if block else 'Usuń węzeł'
        detail=('Nowe pakiety będą nadal widoczne, ale węzeł nie wróci do bazy do czasu odblokowania.'
                if block else 'Kolejny odbiór może ponownie dodać ten węzeł.')
        if not messagebox.askyesno(title,
                                   f'Usunąć z bazy „{name(info,key)}” ({LABELS[network(info)]})?\n\n{detail}',
                                   default='no',parent=parent):
            return
        action=self.network.block_node if block else self.network.remove_node
        if key in self.network.registry and not action(key):
            messagebox.showerror(title,self.network.cache_error,parent=parent)
            return
        self.refresh()
        if self.on_registry_changed:self.on_registry_changed()

    def show_blocked(self):
        window=tk.Toplevel(self)
        window.title('Zablokowane węzły')
        window.transient(self.winfo_toplevel())
        window.geometry('760x340')
        content=ttk.Frame(window,padding=10);content.pack(fill='both',expand=True)
        status=tk.StringVar(master=window)
        ttk.Label(content,textvariable=status,wraplength=710).pack(anchor='w',pady=(0,6))
        rows=ttk.Frame(content);rows.pack(fill='both',expand=True)
        tree=ttk.Treeview(rows,columns=('name','network','id'),show='headings',selectmode='browse',style='Mesh.Treeview')
        for col,label,width in (('name','Nazwa',170),('network','Sieć',95),('id','ID',480)):
            tree.heading(col,text=label);tree.column(col,width=width)
        scrollbar=ttk.Scrollbar(rows,orient='vertical',command=tree.yview)
        scrollbar.pack(side='right',fill='y');tree.pack(side='left',fill='both',expand=True)
        tree.configure(yscrollcommand=scrollbar.set)
        def refresh():
            tree.delete(*tree.get_children())
            for key,label in sorted(self.network.blocked.items(),key=lambda item:item[1].casefold()):
                tree.insert('','end',iid=key,values=(label,'Meshtastic' if key.startswith('sender:') else 'MeshCore',key.removeprefix('sender:')))
            status.set('Odblokowany węzeł wróci po kolejnym odbiorze danych o nim.' if self.network.blocked else 'Brak zablokowanych węzłów.')
            selection_changed()
        def selection_changed(event=None):
            button.state(['!disabled'] if tree.selection() else ['disabled'])
        def unblock():
            selected=tree.selection()
            if not selected:return
            if not self.network.unblock_node(selected[0]):
                messagebox.showerror(window.title(),self.network.cache_error,parent=window)
                return
            self.refresh();refresh()
        button=ttk.Button(content,text='Odblokuj zaznaczony',command=unblock)
        button.pack(side='left',pady=(6,0))
        ttk.Button(content,text='Zamknij',command=window.destroy).pack(side='right',pady=(6,0))
        tree.bind('<<TreeviewSelect>>',selection_changed)
        refresh()

    def open_aprs_fi(self):
        """The selected MeshCom / APRS station on aprs.fi (shown there only if some iGate passed it on)."""
        import webbrowser
        from aprs_is import aprs_fi_url
        selected=self.tree.selection()
        info=self.network.registry.get(selected[0]) if selected else None
        if info and network(info) in CALL_NETWORKS:webbrowser.open(aprs_fi_url(short_id(selected[0])))

    def refresh(self):
        self.blocked_button.configure(text=f'Zablokowane węzły ({len(self.network.blocked)})…')
        self.clear_button.state(['!disabled'] if self.network.registry else ['disabled'])
        selected = self.tree.selection()
        query, kind = self.search.get().strip().casefold(), self.kind.get()
        entries = {}
        for key, info in self.network.registry.items():
            if not self.network.visible(info):continue
            if self.favorites_only.get() and key not in self.network.favorites:continue
            label = role(info)
            if kind == 'Stacje MeshCom' and network(info) != 'meshcom': continue
            if kind == 'Stacje APRS' and network(info) != 'aprs': continue
            if kind == 'Repeatery' and label != 'Repeater': continue
            if kind == 'Companiony' and label != 'Companion': continue
            if kind == 'Pozostałe' and label in ('Repeater', 'Companion'): continue
            if kind not in ('Wszystkie','Stacje MeshCom','Stacje APRS','Repeatery','Companiony','Pozostałe') and label!=kind:continue
            if query and query not in (name(info,key)+' '+key+' '+LABELS[network(info)]).casefold(): continue
            entries[key] = info
        for key in self.tree.get_children():
            if key not in entries: self.tree.delete(key)
        for index, (key, info) in enumerate(sorted(entries.items(), key=lambda v: v[1].get('last_seen', 0), reverse=True)):
            label=('★ ' if key in self.network.favorites else '')+name(info,key)
            values = (label,LABELS[network(info)],role(info),short_id(key)[:12 if network(info) in CALL_NETWORKS else 9 if network(info)=='meshtastic' else 8], 'Zapisany GPS' if has_position(info) else 'Brak GPS', date(info.get('last_seen')),info.get('packet_count',info.get('advert_count','—')))
            self.tree.tag_configure(key, foreground=sender_color(key))
            tags=(key,f"{network(info)}-{'even' if index%2==0 else 'odd'}")
            if self.tree.exists(key): self.tree.item(key, values=values, tags=tags)
            else: self.tree.insert('', 'end', iid=key, values=values, tags=tags)
            self.tree.move(key, '', index)
        if selected and self.tree.exists(selected[0]): self.tree.selection_set(selected[0])
        if getattr(self,'split',None):self.split.schedule()  # UX53-r33: per-network tables
        self.tile_entries=sorted(entries.items(),key=lambda v:v[1].get('last_seen',0),reverse=True)
        self.draw_tiles()
        all_entries = [v for v in self.network.registry.values() if self.network.visible(v)]
        gps = sum(has_position(v) for v in all_entries)
        self.status.set(f'Widoczne: {len(entries)} / {len(all_entries)} · MeshCore: {sum(network(v)=="meshcore" for v in all_entries)} · Meshtastic: {sum(network(v)=="meshtastic" for v in all_entries)} · MeshCom: {sum(network(v)=="meshcom" for v in all_entries)} · APRS: {sum(network(v)=="aprs" for v in all_entries)} · z GPS: {gps}' + (f' · {self.network.cache_error}' if self.network.cache_error else ''))
        self.show_details()

    def tick_tiles(self):
        try:
            if self.winfo_ismapped():self.draw_tiles()
            self.after(30000,self.tick_tiles)
        except tk.TclError:pass

    def draw_tiles(self):
        canvas=self.tiles
        canvas.delete('all')
        colors=palette()
        try:from ui_theme import status_colors
        except ImportError:status_colors=lambda:dict(ok='#1f9d55',warn='#b7791f',idle='#788c92')
        led=status_colors()
        canvas.configure(background=colors['bg'])
        bold,small=self.tile_fonts
        line,height=self.tile_line,self.tile_h
        width=max(1,canvas.winfo_width())
        base=int(TILE_W*line/16)
        count=max(1,(width+8)//(base+8))
        now=time.time()
        selected=self.tree.selection()
        shown=self.tile_entries[:count]
        if not shown:
            canvas.create_text(4,height//2,anchor='w',fill=colors['muted'],font=small,
                               text='Czekam na pierwsze węzły — kafle pokażą ostatnio usłyszane.')
            return
        tile_w=(width-8*(count-1))//count if len(shown)==count else base
        def fit(text,font,room):
            if font.measure(text)<=room:return text
            while text and font.measure(text+'…')>room:text=text[:-1]
            return text+'…'
        for index,(key,info) in enumerate(shown):
            x=index*(tile_w+8);y=1
            active=bool(selected and selected[0]==key)
            canvas.create_rectangle(x,y,x+tile_w,y+height,fill=colors['raised'],
                                    outline=colors['accent'] if active else colors['line'],width=2 if active else 1,tags=('tile',key))
            state=freshness(info.get('last_seen'),now)
            dot=max(8,line//2)
            top=y+6+line//2
            canvas.create_oval(x+12,top-dot//2,x+12+dot,top+dot//2,fill=led.get(state,colors['muted']),outline='',tags=('tile',key))
            label=('★ ' if key in self.network.favorites else '')+name(info,key)
            room=tile_w-24
            canvas.create_text(x+20+dot,top,anchor='w',text=fit(label,bold,room-dot-8),fill=colors['text'],font=bold,tags=('tile',key))
            canvas.create_text(x+12,top+line,anchor='w',fill=colors['muted'],font=small,tags=('tile',key),
                               text=fit(f"{LABELS[network(info)]} · {role(info)}",small,room))
            rssi=info.get('rssi');snr=info.get('snr')
            signal=' · '.join(part for part in (f'RSSI {rssi}' if rssi not in (None,'') else '',f'SNR {snr}' if snr not in (None,'') else '') if part)
            third=ago(info.get('last_seen'),now)+f" · {info.get('packet_count',info.get('advert_count','—'))}×"+(' · '+signal if signal else '')
            canvas.create_text(x+12,top+2*line,anchor='w',fill=colors['accent'] if state=='ok' else colors['muted'],
                               font=small,tags=('tile',key),text=fit(third,small,room))

    def tile_click(self,event):
        hit=self.tiles.find_overlapping(event.x,event.y,event.x,event.y)
        for item in hit:
            tags=[t for t in self.tiles.gettags(item) if t not in ('tile','current')]
            if tags and self.tree.exists(tags[0]):
                self.tree.selection_set(tags[0]);self.tree.see(tags[0]);self.draw_tiles()
                return

    def show_details(self, event=None):
        selected = self.tree.selection()
        info = self.network.registry.get(selected[0]) if selected else None
        self.remove_button.state(['!disabled'] if info else ['disabled'])
        self.block_button.state(['!disabled'] if info else ['disabled'])
        self.map_button.state(['!disabled'] if info and has_position(info) else ['disabled'])
        favorite=bool(selected and selected[0] in self.network.favorites)
        self.favorite_button.configure(text='Usuń z ulubionych' if favorite else 'Dodaj do ulubionych')
        self.favorite_button.state(['!disabled'] if info and self.on_favorite else ['disabled'])
        self.history_button.state(['!disabled'] if info else ['disabled'])
        self.aprsfi_button.state(['!disabled'] if info and network(info) in CALL_NETWORKS else ['disabled'])
        if not info:
            self.detail.set('Zaznacz węzeł, aby zobaczyć GPS, ścieżkę ADVERT i parametry odbioru.')
            self.activity.set('')
            return
        gps = f"{info['lat']:.6f}, {info['lon']:.6f} · zapis GPS: {date(info.get('position_received_at'))}" if has_position(info) else 'Brak zapisanej pozycji GPS — oczekiwanie na ADVERT / Position z pozycją.'
        path=('Ścieżka ADVERT: '+(info.get('last_path') or 'Brak wpisanej ścieżki') if network(info)=='meshcore'
              else 'Ostatnia ścieżka: '+(info.get('last_path') or 'bez przekazań w nagłówku')+(' · '+info['confidence'] if info.get('confidence') else '') if network(info) in CALL_NETWORKS
              else 'Meshtastic: brak pełnej trasy w zwykłym pakiecie. '+info.get('confidence',''))
        self.detail.set(f"{LABELS[network(info)]} · {name(info,selected[0])} · {role(info)} · ID: {short_id(selected[0])}\nGPS: {gps}\n{path}\nSF: {info.get('sf', '—')} · BW: {info.get('bw', '—')} Hz · RSSI: {info.get('rssi', '—')} (jeśli dostarczył go dekoder)")

    def refresh_activity(self):
        from live_network import signal_value
        selected = self.tree.selection()
        info = self.network.registry.get(selected[0]) if selected else None
        if not info or self.activity_records is None:
            self.activity.set('')
            return
        now = time.time()
        records = self.network.node_receptions(selected[0], network(info), self.activity_records())
        totals = {'Nadawca': [0, 0, 0], 'W ścieżce': [0, 0, 0]}
        latest = None
        signal = {}
        for record, kind in records:
            stamp = record.get('received_at')
            if not isinstance(stamp, (int, float)) or not 0 < stamp <= now:
                continue
            latest = stamp if latest is None else max(latest, stamp)
            for index, minutes in enumerate((5, 15, 60)):
                totals[kind][index] += now - stamp <= minutes * 60
            for field in ('rssi', 'snr'):
                value = signal_value(record, field)
                if value != '—' and (field not in signal or stamp > signal[field][0]):
                    signal[field] = (stamp, value)
        latest = latest or info.get('last_seen')
        age = f'{max(0, int(now-latest))} s temu' if latest else '—'
        counts = ' · '.join(f"{kind}: {' / '.join(map(str, values))}" for kind, values in totals.items())
        rssi, snr = (signal.get(field, (0, '—'))[1] for field in ('rssi', 'snr'))
        self.activity.set(f'Bieżący widok · 5 / 15 / 60 min · {counts}\n'
                          f'Ostatnia ramka: {age} · RSSI: {rssi} · SNR: {snr}\n'
                          'Pomiary opisują sygnał odebrany przez SDR, także przy retransmisji.')

    def show_history(self):
        from mesh_tools import signal_history
        selected = self.tree.selection()
        info = self.network.registry.get(selected[0]) if selected else None
        if info and self.activity_records is not None:
            records = self.network.node_receptions(selected[0], network(info), self.activity_records())
            signal_history(self, records, list(self.activity_markers))

    def show_map(self):
        selected = self.tree.selection()
        info = self.network.registry.get(selected[0]) if selected else None
        if info and has_position(info) and self.on_map:
            self.on_map(selected[0], info)

    def toggle_favorite(self):
        selected=self.tree.selection()
        if selected and self.on_favorite:self.on_favorite(selected[0])
