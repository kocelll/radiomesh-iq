"""Read-only recorded session browser; no receiver and no decode/re-key on import."""
from pathlib import Path
from datetime import datetime
import json,time,queue,threading,tkinter as tk
from tkinter import ttk,filedialog,messagebox
from diagnostics import FIELDS
from session_iq import capture_info

def session_exists(folder):
    return any(folder.glob('capture-*/packets.json')) or any(folder.glob('capture-*/iq.npy'))

def iq_fragments(folder):
    fragments=[]
    for path in sorted(folder.glob('capture-*/iq.npy')):
        try:
            metadata=capture_info(path)
            cfg=metadata.get('config',{})
            fragments.append((path,metadata['sample_rate'],cfg.get('frequency'),cfg.get('capture_received_at')))
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            continue
    return fragments

def read_session(folder):
    folder=Path(folder);records=[];warnings=[];settings={};nodes={}
    try:
        data=json.loads((folder/'nodes.json').read_text(encoding='utf-8'))
        if isinstance(data,dict):nodes={k:v for k,v in data.items() if len(k)==64 and all(c in '0123456789ABCDEF' for c in k) and isinstance(v,dict)}
    except (OSError,ValueError):pass
    for capture in sorted(folder.glob('capture-*')):
        if not capture.is_dir():continue
        try:
            data=json.loads((capture/'input.json').read_text(encoding='utf-8'));cfg=data.get('config',{})
            settings[capture.name]={k:cfg[k] for k in FIELDS if k in cfg}
        except (OSError,ValueError,AttributeError,TypeError):cfg={}
        try:
            packet_file=capture/'packets.json'
            if not packet_file.exists() and (capture/'iq.npy').is_file():continue
            if packet_file.stat().st_size>32*1024*1024:raise ValueError('plik ramek przekracza 32 MB')
            data=json.loads(packet_file.read_text(encoding='utf-8'))
            if not isinstance(data,list):raise ValueError('oczekiwano listy ramek')
            for r in data:
                if not isinstance(r,dict):continue
                r=dict(r);at=r.get('received_at',cfg.get('capture_received_at'))
                if not isinstance(at,(float,int)) or isinstance(at,bool) or not 0<at<4102444800:
                    at=packet_file.stat().st_mtime;r['_history_time_estimated']=True
                r['received_at']=at;r['capture']=r.get('capture',capture.name.removeprefix('capture-'));r['_history_id']=str(len(records));records.append(r)
                if len(records)>=100000:warnings.append('Limit 100000 ramek; odczytano tylko początek sesji.');return records,settings,nodes,warnings
        except (OSError,ValueError) as error:warnings.append(f'{capture.name}: {error}')
    records.sort(key=lambda r:r['received_at'])
    return records,settings,nodes,warnings

def parse_time(value):
    return datetime.fromisoformat(value.strip()).timestamp() if value.strip() else None

class Window:
    def __init__(self,parent,root,on_replay=None):
        self.root=Path(root);self.records=[];self.nodes={};self.settings={};self.q=queue.Queue();self.generation=0;self.closed=False
        self.on_replay=on_replay;self.fragments=[]
        self.w=tk.Toplevel(parent);self.w.title('RadioMesh IQ — historia sesji (tylko odczyt)');self.w.geometry('1200x850')
        bar=ttk.Frame(self.w,padding=8);bar.pack(fill='x')
        ttk.Button(bar,text='Wybierz folder sesji',command=self.browse).pack(side='left')
        self.choice=ttk.Combobox(bar,state='readonly',width=38);self.choice.pack(side='left',padx=6);self.choice.bind('<<ComboboxSelected>>',lambda e:self.load(self.root/self.choice.get()))
        ttk.Button(bar,text='Odśwież listę',command=self.refresh).pack(side='left')
        self.info=tk.StringVar(value='Wybierz sesję. Historia nie uruchamia radia i nie zmienia zapisanych plików.')
        ttk.Label(self.w,textvariable=self.info,wraplength=1150).pack(fill='x',padx=8)
        filters=ttk.Frame(self.w,padding=8);filters.pack(fill='x');self.start=tk.StringVar();self.end=tk.StringVar();self.search=tk.StringVar()
        for label,var in [('Od',self.start),('Do',self.end),('Szukaj',self.search)]:
            ttk.Label(filters,text=label).pack(side='left');ttk.Entry(filters,textvariable=var,width=22).pack(side='left',padx=4)
        ttk.Button(filters,text='Zastosuj',command=self.apply).pack(side='left',padx=4)
        ttk.Button(filters,text='Cała sesja',command=self.reset).pack(side='left')
        ttk.Label(self.w,text='Czas lokalny odbioru: RRRR-MM-DD GG:MM:SS. Puste granice = bez ograniczenia.').pack(anchor='w',padx=8)
        tabs=ttk.Notebook(self.w);tabs.pack(fill='both',expand=True);self.tabs=tabs
        frames=ttk.Frame(tabs);tabs.add(frames,text='Ramki i szczegóły');self.frames=frames
        self.tree=ttk.Treeview(frames,columns=('time','type','sender','channel','route','text'),show='headings',height=10)
        for key,label,width in [('time','Odebrano',180),('type','Typ',100),('sender','Nadawca',160),('channel','Kanał',100),('route','Ścieżka',180),('text','Treść / opis',300)]:self.tree.heading(key,text=label);self.tree.column(key,width=width)
        scroll=ttk.Scrollbar(frames,command=self.tree.yview);scroll.pack(side='right',fill='y');self.tree.configure(yscrollcommand=scroll.set);self.tree.pack(fill='both',expand=True)
        from table_layout import FitColumns
        self.fit=FitColumns(self.tree)
        ttk.Button(frames,text='Pokaż wybraną trasę na mapie',command=self.show_map).pack(anchor='w',padx=6)
        self.detail=tk.Text(frames,wrap='word',height=7,state='disabled');self.detail.pack(fill='x')
        self.chat=tk.Text(tabs,wrap='word',state='disabled');tabs.add(self.chat,text='Wiadomości')
        iq=ttk.Frame(tabs,padding=8);tabs.add(iq,text='Fragmenty I/Q')
        ttk.Label(iq,text='Środek RF i próbkowanie pochodzą z nagrania. Przed dekodowaniem ustaw w głównym oknie przesunięcie kanału, protokół i szerokość pasma.',wraplength=1100).pack(fill='x')
        self.iq_tree=ttk.Treeview(iq,columns=('capture','time','center','rate'),show='headings',selectmode='browse')
        for column,title in [('capture','Fragment'),('time','Odebrano'),('center','Środek RF (Hz)'),('rate','Próbkowanie (S/s)')]:
            self.iq_tree.heading(column,text=title)
        self.iq_tree.pack(fill='both',expand=True)
        self.iq_tree.bind('<Double-1>',self.preview_iq)
        actions=ttk.Frame(iq)
        actions.pack(fill='x',pady=6)
        ttk.Button(actions,text='Pokaż widmo',command=self.preview_iq).pack(side='left',padx=(0,6))
        ttk.Button(actions,text='Dekoduj ponownie z bieżącymi ustawieniami',command=self.replay,state='normal' if on_replay else 'disabled').pack(side='left')
        from live_network import Panel
        self.map=Panel(tabs,cache=False);tabs.add(self.map,text='Mapa i trasy');self.map.on_frame=self.choose_record
        self.map.history_mode=True
        def recorded_routes():self.map.resume_live();self.map.live_button.configure(text='Trasy z wybranego zakresu')
        self.map.live_button.configure(text='Trasy z wybranego zakresu',command=recorded_routes)
        self.tree.bind('<<TreeviewSelect>>',self.select)
        self.w.protocol('WM_DELETE_WINDOW',self.close);self.refresh();self.w.after(100,self.poll)
    def refresh(self):
        names=[p.name for p in self.root.iterdir() if p.is_dir() and session_exists(p)] if self.root.exists() else []
        self.choice['values']=sorted(names,reverse=True)
        if names:self.choice.current(0);self.load(self.root/self.choice.get())
    def browse(self):
        folder=filedialog.askdirectory(parent=self.w,initialdir=self.root,title='Folder jednej sesji albo katalog wszystkich sesji')
        if not folder:return
        path=Path(folder)
        if session_exists(path):self.load(path)
        else:self.root=path;self.refresh()
    def load(self,folder):
        self.generation+=1;generation=self.generation;self.info.set('Odczytuję '+str(folder));self.folder=Path(folder)
        self.fragments=[]
        self.iq_tree.delete(*self.iq_tree.get_children())
        def worker():
            try:self.q.put((generation,(*read_session(folder),iq_fragments(Path(folder)))))
            except Exception as error:self.q.put((generation,error))
        threading.Thread(target=worker,daemon=True).start()
    def poll(self):
        if self.closed:return
        try:
            generation,result=self.q.get_nowait()
            if generation==self.generation:
                if isinstance(result,Exception):self.info.set('Błąd odczytu: '+str(result))
                else:
                    self.records,self.settings,self.nodes,self.warnings,self.fragments=result
                    for index,(path,rate,center,at) in enumerate(self.fragments):
                        stamp=datetime.fromtimestamp(at).strftime('%Y-%m-%d %H:%M:%S') if isinstance(at,(int,float)) and 0<at<4102444800 else '—'
                        self.iq_tree.insert('','end',iid=str(index),values=(path.parent.name,stamp,center or '—',rate))
                    self.reset()
        except queue.Empty:pass
        self.w.after(100,self.poll)
    def replay(self,event=None):
        selected=self.iq_tree.selection()
        if not selected or self.on_replay is None:return
        path=self.fragments[int(selected[0])][0]
        try:self.queue_replay(path)
        except (OSError,ValueError,KeyError,TypeError) as error:
            messagebox.showerror('Ponowne dekodowanie',str(error),parent=self.w)
    def queue_replay(self,path,**selection):
        self.on_replay(path,**selection)
        self.info.set(f'{path.parent.name}: przekazano do dekodera. Wyniki pojawią się w głównym oknie.')
    def preview_iq(self,event=None):
        selected=self.iq_tree.selection()
        if not selected:return
        from session_iq import show_preview
        path=self.fragments[int(selected[0])][0]
        try:show_preview(self.w,path,self.queue_replay if self.on_replay else None)
        except (OSError,ValueError,KeyError,TypeError) as error:
            messagebox.showerror('Widmo I/Q',str(error),parent=self.w)
    def reset(self):self.start.set('');self.end.set('');self.search.set('');self.apply()
    def apply(self):
        try:
            start,end=parse_time(self.start.get()),parse_time(self.end.get())
            if end is not None and '.' not in self.end.get():end+=.999999
            if start is not None and end is not None and start>end:raise ValueError('Początek jest późniejszy niż koniec.')
        except (ValueError,OSError,OverflowError) as error:messagebox.showerror('Zakres czasu',str(error),parent=self.w);return
        from chat import Messages
        from frame_presentation import sender
        from table_layout import short_path
        from live_network import Network
        query=self.search.get().casefold().split()
        selected=[r for r in self.records if (start is None or r['received_at']>=start) and (end is None or r['received_at']<=end) and all(word in json.dumps(r,ensure_ascii=False,default=str).casefold() for word in query)]
        shown=selected[-10000:];self.visible={r['_history_id']:r for r in shown};self.tree.delete(*self.tree.get_children())
        model=Network();model.registry={key:dict(value) for key,value in self.nodes.items()}
        for r in self.records:
            if (end is None or r['received_at']<=end) and r.get('mc_type')=='ADVERT' and r.get('confidence')=='verified':model.feed(r)
        model.records.clear();model.rebuild();self.map.model=model;self.map.route_records=[];self.map.selected_record=None;self.map.selected_node=None;self.map.last_packet='';self.map.route_choice.set('')
        self.map.positions.clear();self.map.new_packets=0
        messages=Messages()
        self.map.follow.set(False)
        for r in shown:
            at=datetime.fromtimestamp(r['received_at']).strftime('%Y-%m-%d %H:%M:%S')+(' ~' if r.get('_history_time_estimated') else '')
            self.tree.insert('',0,iid=r['_history_id'],values=(at,r.get('mc_type',r.get('proto','?')),sender(r),r.get('mc_channel','—'),short_path(r),r.get('text') or r.get('summary','')))
            messages.add(r,r['capture'])
        for r in shown[-300:]:self.map.feed(r)
        values=list(self.map.route_choice['values'])
        if values:values[0]='Trasy zapisane — wybrany zakres';self.map.route_choice['values']=values;self.map.route_choice.current(0)
        if shown:self.map.last_packet=datetime.fromtimestamp(shown[-1]['received_at']).strftime('%Y-%m-%d %H:%M:%S')+' · '+str(shown[-1].get('mc_type',shown[-1].get('proto','?')))
        self.map.follow.set(False);self.map.reset_view()
        self.chat.configure(state='normal');self.chat.delete('1.0','end')
        for item in sorted(messages.items.values(),key=lambda item:item['record']['received_at'],reverse=True):
            r=item['record'];at=datetime.fromtimestamp(r['received_at']).strftime('%Y-%m-%d %H:%M:%S')
            self.chat.insert('end',f"{at} · {r.get('mc_channel','—')} · {sender(r)} · odebrano {item['count']}× · {r.get('confidence','nieokreślona')}\n{r.get('text') or r.get('summary','')}\nTrasy: {'; '.join(item['routes'])}\n\n")
        self.chat.configure(state='disabled');self.set_detail('Zaznacz ramkę. Mapę i wiadomości ogranicza ten sam filtr czasu i wyszukiwania.')
        estimated=sum(bool(r.get('_history_time_estimated')) for r in shown)
        self.info.set(f'{getattr(self,"folder",self.root)} · ramki: {len(shown)} / {len(selected)} pasujących / {len(self.records)} zapisanych · wiadomości: {len(messages.items)} · czas szacowany (~): {estimated}'+(' · limit widoku: ostatnie 10000 ramek' if len(selected)>10000 else '')+(' · '+ '; '.join(getattr(self,'warnings',[])[:3]) if getattr(self,'warnings',[]) else ''))
    def set_detail(self,text):self.detail.configure(state='normal');self.detail.delete('1.0','end');self.detail.insert('end',text);self.detail.configure(state='disabled')
    def select(self,event=None):
        selected=self.tree.selection();r=self.visible.get(selected[0]) if selected else None
        if r:
            from table_layout import full_path
            self.set_detail(f"Fragment {r['capture']} · {datetime.fromtimestamp(r['received_at'])} · {r.get('confidence','nieokreślona')}\nŚcieżka z nagłówka:\n{full_path(r)}\n\n{r.get('text') or r.get('summary','Brak odczytanej treści')}\n\nUstawienia fragmentu: {self.settings.get('capture-'+str(r['capture']).zfill(4),{})}")
    def show_map(self):
        selected=self.tree.selection()
        if selected:self.map.set_records([self.visible[selected[0]]]);self.tabs.select(self.map)
    def choose_record(self,r):
        key=r.get('_history_id')
        if key in self.visible:self.tabs.select(self.frames);self.tree.selection_set(key);self.tree.see(key);self.select()
    def close(self):self.closed=True;self.map.closed=True;self.w.destroy()
