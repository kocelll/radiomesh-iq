"""Received route evidence, without inventing relay identities or coordinates."""
import tkinter as tk
from tkinter import ttk
from chat import identity,frame_time
from meshcore_region import label as region_label
from ui_theme import sender_color, palette

def hops(record):
    if record.get('proto')=='meshtastic':return [],'Meshtastic: pełna lista repeaterów nie jest dostępna. '+identity(record)[1]
    if record.get('proto')=='meshcom' and record.get('relays') is not None:
        relays=list(record.get('relays') or [])
        return relays,('Ścieżka MeshCom z nagłówka: stacje, które przekazały ramkę.' if relays else 'MeshCom: brak przekazań w nagłówku (odbiór bezpośredni albo pierwsza transmisja).')
    if record.get('proto') in ('lora_aprs','aprs_afsk','meshcom'):
        return [],'Trasa APRS (wpis w nagłówku, nie potwierdzenie wykonanych przeskoków): '+identity(record)[1]
    if record.get('proto')!='meshcore' and not record.get('mc_type'):return [],'Protokół nierozpoznany — brak ustalonej ścieżki.'
    try:
        raw=bytes.fromhex(record['raw_hex']);pos=5 if raw[0]&3 in (0,3) else 1
        if raw[0]>>6:raise ValueError()
        count=raw[pos]&63;size=(raw[pos]>>6)+1;end=pos+1+size*count
        if size>3 or end>=len(raw):raise ValueError()
        path=[raw[i:i+size].hex().upper() for i in range(pos+1,end,size)]
        return path,('Ścieżka zapisana w odebranej ramce. Skróty identyfikatorów mogą być niejednoznaczne.' if path else 'Brak wpisanej ścieżki. Nie dowodzi to bezpośredniego odbioru.')
    except (ValueError,KeyError,IndexError,TypeError):return [],'Niepełna lub nierozpoznana ramka — brak ustalonej ścieżki.'

def route_groups(records):
    groups={}
    for record in records:
        label=identity(record)[1]
        previous,count=groups.get(label,(record,0))
        newest=max((previous,record),key=lambda item:item.get('received_at') or 0)
        groups[label]=(newest,count+1)
    return [(label,record,count) for label,(record,count) in groups.items()]

def compare_paths(first,second):
    shared_start=[]
    for left,right in zip(first,second):
        if left!=right:break
        shared_start.append(left)
    second_edges=set(zip(second,second[1:]))
    common_edges=list(dict.fromkeys(edge for edge in zip(first,first[1:]) if edge in second_edges))
    return shared_start,common_edges

def compare_receptions(parent,records,has_relay_gps,on_map):
    dialog=tk.Toplevel(parent)
    dialog.title('Porównanie tras MeshCore')
    dialog.transient(parent.winfo_toplevel())
    dialog.geometry('760x410')
    labels=[f"Kopia {i+1} · fragment {r.get('capture','—')} · {frame_time(r)}"
            for i,r in enumerate(records)]
    first_path=hops(records[0])[0]
    different=next((i for i,r in enumerate(records[1:],1) if hops(r)[0]!=first_path),1)
    picks=[]
    for title,index in (('Kopia A',0),('Kopia B',different)):
        bar=ttk.Frame(dialog)
        bar.pack(fill='x',padx=10,pady=4)
        ttk.Label(bar,text=title).pack(side='left',padx=(0,8))
        picker=ttk.Combobox(bar,values=labels,state='readonly')
        picker.current(index)
        picker.pack(side='left',fill='x',expand=True)
        picks.append(picker)
    actions=ttk.Frame(dialog)
    actions.pack(side='bottom',fill='x',padx=10,pady=(0,8))
    def show_path(picker):
        record=records[picker.current()]
        dialog.destroy()
        on_map(record)
    map_buttons=[]
    for title,picker in zip(('A','B'),picks):
        button=ttk.Button(actions,text=f'Pokaż trasę {title} na mapie',command=lambda picker=picker:show_path(picker))
        button.pack(side='left',padx=(0,6))
        map_buttons.append(button)
    result=tk.Text(dialog,wrap='word',padx=8,pady=8)
    scrollbar=ttk.Scrollbar(dialog,command=result.yview)
    scrollbar.pack(side='right',fill='y',pady=8)
    result.configure(yscrollcommand=scrollbar.set)
    result.pack(fill='both',expand=True,padx=10,pady=8)
    def update(event=None):
        a,b=(picker.current() for picker in picks)
        paths=[hops(records[index])[0] for index in (a,b)]
        for button,path in zip(map_buttons,paths):
            button.state(['!disabled'] if path else ['disabled'])
        if a==b:
            lines=['Wybierz dwie różne kopie.']
        else:
            first,second=paths
            common,edges=compare_paths(first,second)
            lines=[]
            for title,path in (('A',first),('B',second)):
                lines.append(f"{title} · "+(' → '.join(path) or 'brak odczytanych wpisów ścieżki'))
                missing=[f'{left} → {right}' for left,right in zip(path,path[1:])
                         if not (has_relay_gps(left) and has_relay_gps(right))]
                if missing:lines.append('Odcinki bez GPS lub jednoznacznego ID · '+', '.join(missing))
            if first and second:
                lines.append('Wspólny początek · '+(' → '.join(common) or 'brak'))
                if first==second:lines.append('Identyczne wpisy ścieżki')
                else:
                    i=len(common)
                    lines.append(f"Pierwsza różnica · wpis {i+1} · A: {first[i] if i<len(first) else 'koniec'} · B: {second[i] if i<len(second) else 'koniec'}")
                common_ids=list(dict.fromkeys(prefix for prefix in first if prefix in second))
                lines.append('Wpisy obecne w obu ścieżkach · '+(', '.join(common_ids) or 'brak'))
                lines.append('Wspólne odcinki · '+(', '.join(f'{left} → {right}' for left,right in edges) or 'brak'))
            lines.append('Porównanie używa skrótów ID zapisanych w nagłówkach ramek.')
        result.configure(state='normal')
        result.delete('1.0','end')
        result.insert('1.0','\n\n'.join(lines))
        result.configure(state='disabled')
    for picker in picks:picker.bind('<<ComboboxSelected>>',update)
    dialog.bind('<Escape>',lambda event:dialog.destroy())
    update()

class Panel(ttk.Frame):
    def __init__(self,parent):
        super().__init__(parent,padding=12);self.records=[];self.history=[];self.history_enabled=True
        ttk.Label(self,text='Trasa odebranego pakietu',font=('Segoe UI',12,'bold')).pack(anchor='w')
        ttk.Label(self,text='Wybierz wcześniejszą ramkę / odebraną kopię:').pack(anchor='w')
        self.choice=ttk.Combobox(self,state='readonly')
        self.pick_button=ttk.Button(self,text='Wybierz ramkę / kopię ▾',command=self.toggle_table);self.pick_button.pack(fill='x',pady=8)
        self.views=ttk.Panedwindow(self,orient='vertical')
        self.table_frame=ttk.Frame(self.views);self.table_open=False
        self.table=ttk.Treeview(self.table_frame,columns=('time','nr','type','channel','path'),show='headings',height=8,selectmode='browse')
        for col,title,width in [('time','Czas',170),('nr','Fragment',70),('type','Typ',140),('channel','Kanał',150),('path','Ścieżka z nagłówka',350)]:
            self.table.heading(col,text=title);self.table.column(col,width=width,minwidth=50)
        self.table.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(self.table_frame,orient='vertical',command=self.table.yview);scroll.pack(side='right',fill='y');self.table.configure(yscrollcommand=scroll.set)
        self.table.bind('<ButtonRelease-1>',self.choose_table);self.table.bind('<Return>',self.choose_table)
        bar=ttk.Frame(self);bar.pack(fill='x')
        self.bar=bar
        ttk.Button(bar,text='Pokaż tę trasę na mapie',command=self.show_on_map).pack(side='left',padx=6)
        self.info=tk.StringVar(value='Zaznacz ramkę lub kliknij wiadomość w Rozmowie.');ttk.Label(self,textvariable=self.info,wraplength=900).pack(anchor='w')
        self.views.pack(fill='both',expand=True,pady=6)
        diagram=ttk.Frame(self.views)
        self.views.add(diagram,weight=3)
        self.canvas=tk.Canvas(diagram,height=230,bg='#eef4f5',highlightthickness=0);self.canvas.pack(side='left',fill='both',expand=True)
        self.canvas._radiomesh_surface=True
        scroll=ttk.Scrollbar(diagram,orient='vertical',command=self.canvas.yview);scroll.pack(side='right',fill='y');self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.bind('<Configure>',lambda e:self.render())
        self.note=tk.StringVar();ttk.Label(self,textvariable=self.note,wraplength=900).pack(anchor='w',pady=8)
        from preferences import PaneLayout
        self.layout=PaneLayout(self.views,lower_grows=False)
        self.views.bind('<Configure>',lambda event:self.layout.apply('normal',[.42]))
    def toggle_table(self):
        self.table_open=not self.table_open
        if self.table_open:
            self.views.insert(0,self.table_frame,weight=2)
            self.layout.apply('normal',[.42])
        else:
            self.views.forget(self.table_frame)
            self.layout.show_controls()
    def choose_table(self,event=None):
        selected=self.table.selection()
        if not selected:return
        self.choice.current(int(selected[0]));self.render()
        if self.table_open:self.toggle_table()
    def fill_table(self):
        self.table.delete(*self.table.get_children())
        for i,r in enumerate(self.records):
            self.table.insert('', 'end',iid=str(i),values=(frame_time(r),r.get('capture','—'),r.get('mc_type',r.get('proto','?')),r.get('mc_channel','—'),' → '.join(hops(r)[0]) or 'Brak ścieżki'))
    def set_records(self,records,*,include_history=True):
        self.records=list(records)
        self.history_enabled=include_history
        if records and include_history:
            seen={(r.get('capture'),r.get('raw_hex')) for r in self.records}
            for r in reversed(self.history):
                key=(r.get('capture'),r.get('raw_hex'))
                if key not in seen:self.records.append(r);seen.add(key)
        self.choice['values']=[f"Ramka / kopia {i+1} · fragment {r.get('capture','—')} · {frame_time(r)}" for i,r in enumerate(self.records)]
        if self.records:self.choice.current(0)
        else:self.choice.set('')
        self.fill_table()
        self.render()
    def add_record(self,record):
        self.add_records([record])
    def add_records(self,records):
        self.history.extend(dict(record) for record in records);self.history=self.history[-300:]
        if not self.history_enabled:return
        if not self.records:self.set_records(list(reversed(self.history)))
        else:
            selected=self.records[max(0,self.choice.current())]
            self.set_records(list(reversed(self.history)))
            for i,r in enumerate(self.records):
                if (r.get('capture'),r.get('raw_hex'))==(selected.get('capture'),selected.get('raw_hex')):self.choice.current(i);break
            self.render()
    def render(self):
        c=self.canvas;c.delete('all');c.xview_moveto(0)
        colors=palette();c.configure(background=colors['bg'])
        if not self.records:
            self.info.set('Zaznacz ramkę lub kliknij wiadomość w Rozmowie.');self.note.set('');self.pick_button.configure(text='Wybierz ramkę / kopię ▾');return
        r=self.records[max(0,self.choice.current())];path,note=hops(r)
        self.pick_button.configure(text=f"Fragment {r.get('capture','—')} · {frame_time(r)} · wybierz z tabeli ▾")
        self.info.set(f"{r.get('mc_type',r.get('proto','?'))} · kanał: {r.get('mc_channel',r.get('chan','—'))} · region: {region_label(r)}\n{len(path)} wpisów ścieżki" if path else f"{r.get('mc_type',r.get('proto','?'))} · region: {region_label(r)} · brak pełnej ścieżki")
        nodes=[('Nadawca',str(r.get('from') or 'nieznany'))]+[('Wpis ścieżki',p) for p in path]+[('Adresat',str(r.get('to') or 'nieznany'))]
        width=max(240,c.winfo_width());columns=max(1,(width-20)//150)
        previous=None
        for i,(role,name) in enumerate(nodes):
            row,col=divmod(i,columns)
            # Snake rows keep the arrows in route order without horizontal scrolling.
            if row%2:col=columns-1-col
            x=10+col*150;y=10+row*100
            if previous:
                px,py=previous
                if py==y:
                    a,b=(px+132,x) if x>px else (px,x+132)
                    c.create_line(a,py+38,b,y+38,fill='#087e8b',width=2,arrow='last',dash=() if path else (4,4))
                else:c.create_line(px+66,py+76,x+66,y,fill='#087e8b',width=2,arrow='last')
            c.create_rectangle(x,y,x+132,y+76,fill=colors['panel'],outline=colors['line'])
            c.create_text(x+66,y+18,text=f'{i+1}. {role}',fill=colors['muted'],font=('Segoe UI',9))
            c.create_text(x+66,y+48,text=name,width=120,fill=sender_color(name),font=('Segoe UI',9,'bold'))
            previous=(x,y)
        c.configure(scrollregion=(0,0,width,((len(nodes)-1)//columns+1)*100))
        self.note.set(note+'\nSchemat nie jest mapą geograficzną. Brak potwierdzonych pozycji węzłów; adresat nie oznacza potwierdzenia dostarczenia.')
    def show_on_map(self):
        self.render()
        if self.records and getattr(self,'on_select',None):self.on_select(self.records[max(0,self.choice.current())])
    def step(self,delta):
        if self.records:self.choice.current(max(0,min(len(self.records)-1,self.choice.current()+delta)));self.show_on_map()
