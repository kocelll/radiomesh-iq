"""Local live topology and geographic positions from received packets."""
import math,time,hashlib
import csv
from collections import deque
from pathlib import Path
import json,tkinter as tk
from tkinter import filedialog, messagebox, ttk
from chat import frame_time, identity
from route_panel import hops
from meshcore_region import label as region_label
import packet_describe
from ui_theme import LIGHT,palette,sender_color
from heard_nodes import network,mt_key,mt_role,valid_key,position,name,role,NETWORKS,LABELS,CALL_NETWORKS,call_key,short_id

GRAPH_DETAIL='Graf pokazuje ścieżki zapisane w pakietach. Mapa korzysta z MeshCore ADVERT i Meshtastic Position. Widoczność zależy od wybranej sieci.'
BLOCKED_KEY='_blocked_nodes'

MAP_LOOKS=('Kolorowa','Szara','Ciemna')
ROUTE_COLORS_DARK=('#ffd600','#38a8ff','#ff5fd7','#2ee6a6')     # on dark maps
ROUTE_COLORS_LIGHT=('#e3001b','#0b4fd6','#a3009c','#00875a')    # on light / street maps

def map_pref(key,default=None):
    import preferences
    try:
        data=json.loads(preferences.path().read_text(encoding='utf-8'))
        return data.get(key,default) if isinstance(data,dict) else default
    except (OSError,ValueError):return default

def load_map_look():
    value=map_pref('map_look')
    return value if value in MAP_LOOKS else 'Ciemna'   # dark map by default (user's choice, r26)

def load_route_colors():
    value=map_pref('route_colors')
    ok=isinstance(value,list) and len(value)==4 and all(isinstance(v,str) and len(v)==7 and v.startswith('#') for v in value)
    return list(value) if ok else None

def load_route_width():
    value=map_pref('route_width',2)
    return int(value) if isinstance(value,(int,float)) and 1<=value<=6 else 2

def save_map_look(value):save_map_pref('map_look',value)

def save_map_pref(key,value):
    import preferences
    target=preferences.path()
    try:
        try:data=json.loads(target.read_text(encoding='utf-8'))
        except (OSError,ValueError):data={}
        if not isinstance(data,dict):data={}
        data[key]=value
        target.parent.mkdir(parents=True,exist_ok=True)
        temporary=target.with_suffix('.look.tmp')
        temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target)
    except OSError:pass

def short_status(status):
    """Hop position status in a few letters (the column is narrow)."""
    if status=='GPS':return 'GPS'
    if status=='Brak GPS':return 'bez GPS'
    if status.endswith('pasujące węzły') or status.endswith('pasujących węzłów'):return status.split()[0]+' możliwe'
    return 'nieznany'

def marquee_text(caption,step,pause=10):
    """Caption rotated by `step` characters; holds the start for `pause` steps on every lap."""
    loop=caption+'     '
    position=step%(len(loop)+pause)-pause
    return caption if position<=0 else loop[position:]+loop[:position]

def signal_value(record,field):
    value=record.get(field)
    return f'{value:g}' if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else '—'

class Network:
    def __init__(self,cache=None):
        self.visible_networks=set(NETWORKS)
        self.records=deque(maxlen=300);self.registry={};self.nodes={};self.edges={};self.path=[];self.resolved={};self.cache=Path(cache) if cache else None;self.cache_error=''
        self.favorites_path=self.cache.with_name('mesh-favorite-nodes.json') if self.cache else None
        self.favorites=set()
        self.blocked={}
        if self.cache:
            try:
                entries=json.loads(self.cache.read_text(encoding='utf-8'))
                blocked=entries.get(BLOCKED_KEY)
                if isinstance(blocked,dict):
                    self.blocked={key:label for key,label in blocked.items() if valid_key(key) and isinstance(label,str)}
                for key,info in entries.items():
                    if valid_key(key) and key not in self.blocked and isinstance(info,dict):self.registry[key]=info
            except (OSError,ValueError,AttributeError):pass
            try:
                keys=json.loads(self.favorites_path.read_text(encoding='utf-8'))
                if isinstance(keys,list):self.favorites={key for key in keys if isinstance(key,str) and valid_key(key)}
            except (OSError,ValueError):pass
        self.rebuild()
    def toggle_favorite(self,key):
        if key not in self.registry or not valid_key(key):return False
        updated=self.favorites^{key}
        if self.favorites_path:
            target=self.favorites_path
            target.parent.mkdir(parents=True,exist_ok=True)
            temporary=target.with_suffix('.tmp')
            temporary.write_text(json.dumps(sorted(updated)),encoding='utf-8')
            temporary.replace(target)
        self.favorites=updated
        self.rebuild()
        return True
    def save_registry(self, entries=None, *, blocked=None):
        if not self.cache:return True
        try:
            self.cache.parent.mkdir(parents=True,exist_ok=True)
            tmp=self.cache.with_suffix('.tmp')
            data=dict(self.registry if entries is None else entries)
            blocked=self.blocked if blocked is None else blocked
            if blocked:data[BLOCKED_KEY]=blocked
            tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
            tmp.replace(self.cache)
        except OSError as error:
            self.cache_error=f'Nie udało się zapisać bazy węzłów. {error}'
            return False
        self.cache_error=''
        return True

    def clear_registry(self):
        if not self.save_registry({}):
            return False
        self.registry.clear()
        self.rebuild()
        return True

    def remove_node(self, key):
        if key not in self.registry:
            return False
        remaining = self.registry.copy()
        del remaining[key]
        if not self.save_registry(remaining):
            return False
        del self.registry[key]
        self.rebuild()
        return True

    def block_node(self,key):
        if key not in self.registry or not valid_key(key):return False
        info=self.registry[key]
        blocked={**self.blocked,key:name(info,key)}
        remaining={k:v for k,v in self.registry.items() if k!=key}
        if not self.save_registry(remaining,blocked=blocked):return False
        self.blocked=blocked
        del self.registry[key]
        self.rebuild()
        return True

    def unblock_node(self,key):
        if key not in self.blocked:return False
        blocked={k:v for k,v in self.blocked.items() if k!=key}
        if not self.save_registry(blocked=blocked):return False
        self.blocked=blocked
        return True
    def resolve(self,prefix):
        prefix=prefix.upper()
        if prefix in self.resolved:return self.resolved[prefix]
        matches=self.relay_matches(prefix)
        if prefix not in self.resolved:self.resolved[prefix]=matches[0] if len(matches)==1 else 'hash:'+prefix
        return self.resolved[prefix]
    def relay_matches(self,prefix):
        return [key for key,info in self.registry.items() if network(info)=='meshcore' and key.startswith(prefix)]

    def relay_details(self,record):
        if not self.visible(record):return []
        if network(record) in CALL_NETWORKS:
            return [(k,short_id(k),short_id(k),'GPS' if position(self.registry.get(k,{})) else 'Brak GPS') for k in self.call_path(record)[1:]]
        rows=[]
        for prefix in hops(record)[0]:
            key=self.resolve(prefix)
            if key.startswith('hash:'):
                count=len(self.relay_matches(prefix))
                label=prefix
                status=f'{count} pasujące węzły' if count else 'Skrót nierozpoznany'
            else:
                info=self.registry[key]
                label=name(info,key)
                status='GPS' if position(info) else 'Brak GPS'
            rows.append((key,prefix,label,status))
        return rows
    def set_networks(self,values):
        self.visible_networks=set(values)&set(NETWORKS);self.rebuild()
    def visible(self,record):return network(record) in self.visible_networks
    def node_details(self,key,label,record):
        info=self.registry.get(key,{})
        return {'label':name(info,key) if info else label,'record':record,
                'lat':info.get('lat'),'lon':info.get('lon'),'proto':network(info or record),
                'ambiguous':key.startswith('hash:')}

    def rebuild(self):
        self.nodes={};self.edges={};self.path=[];self.resolved={}
        def node(key,label,record):
            if key not in self.nodes and len(self.nodes)>=300:return False
            self.nodes[key]=self.node_details(key,label,record)
            return True
        for key in sorted(self.registry,key=lambda key:key not in self.favorites):
            info=self.registry[key]
            if self.visible(info):node(key,key,info)
            if len(self.nodes)>=300:break
        for r in self.records:
            if not self.visible(r):continue
            if network(r) in CALL_NETWORKS:
                path=[k for k in self.call_path(r) if node(k,short_id(k),r)]
                for a,b in zip(path,path[1:]):
                    if a in self.nodes and b in self.nodes and len(self.edges)<800:
                        edge=self.edges.setdefault((a,b),{'count':0,'record':r});edge['count']+=1;edge['record']=r
                self.path=path
                continue
            path=[];source=r.get('from')
            if r.get('mc_type')=='ADVERT' and r.get('confidence')=='verified' and str(r.get('mc_pubkey','')).upper() in self.registry:
                source='MC:'+str(r['mc_pubkey']).upper()
            if source and str(source).startswith('MC:') and str(source)[3:].upper() in self.blocked:
                pass
            elif mt_key(source) in self.blocked:
                pass
            elif source and str(source).startswith('MC:'):
                key=self.resolve(str(source)[3:]);node(key,str(source),r);path.append(key)
            elif source:
                key='sender:'+str(source);node(key,str(source),r);path.append(key)
            for prefix in hops(r)[0]:
                key=self.resolve(prefix)
                if node(key,prefix,r):path.append(key)
            # Sender/address and relay-path are kept distinct; no delivery edge.
            for a,b in zip(path,path[1:]):
                if a!=b and a in self.nodes and b in self.nodes and len(self.edges)<800:
                    edge=self.edges.setdefault((a,b),{'count':0,'record':r});edge['count']+=1;edge['record']=r
            self.path=path
    def call_path(self,r):
        """MeshCom / APRS: sender then relays, as station keys (unknown calls skipped)."""
        net=network(r)
        calls=[r.get('from'),*(r.get('relays') or [])]
        keys=[call_key(net,c) for c in calls if c]
        return [k for i,k in enumerate(keys) if k and k not in self.blocked and (not i or k!=keys[i-1])]
    def feed_station(self,r):
        net=network(r);key=call_key(net,r.get('from'))
        if not key or key in self.blocked:return False
        info=dict(self.registry.get(key,{}));info.update(proto=net,callsign=key.split(':',1)[1])
        info['last_seen']=r.get('received_at',time.time());info['packet_count']=int(info.get('packet_count',0))+1
        p=r.get('position') or {}
        lat,lon=r.get('lat',p.get('latitude')),r.get('lon',p.get('longitude'))
        if position(dict(lat=lat,lon=lon)):info.update(lat=lat,lon=lon,position_received_at=info['last_seen'])
        if r.get('hardware'):info['hardware']=r['hardware']
        if r.get('confidence'):info['confidence']=r['confidence']
        info['last_path']=' → '.join(r.get('relays') or []) or ''
        for field in ('rssi','sf','bw'):
            if isinstance(r.get(field),(int,float)):info[field]=r[field]
        self.registry[key]=info;self.save_registry()
        self.records.append(dict(r));self.rebuild()
        return True
    def feed(self,r):
        if network(r) in CALL_NETWORKS:return self.feed_station(r)
        if r.get('proto') not in ('meshcore','meshtastic'):return False
        mt=mt_key(r.get('from')) if r.get('proto')=='meshtastic' and r.get('decrypted') else None
        if mt and mt not in self.blocked:
            key=mt;info=dict(self.registry.get(key,{}));info['proto']='meshtastic'
            info['last_seen']=r.get('received_at',time.time());info['packet_count']=int(info.get('packet_count',0))+1
            # Only the sender's NodeInfo and Position describe this node. Waypoints,
            # map reports, text and relay hashes must not overwrite its GPS/role.
            if r.get('portnum')==4 or r.get('port_name')=='NODEINFO_APP':
                for field in ('node_long','node_short','hw'):
                    if r.get(field) is not None:info[field]=r[field]
                info['role']=mt_role(r.get('role')) # proto3 enum zero default
            if (r.get('portnum')==3 or r.get('port_name')=='POSITION_APP') and position(r):
                info.update(lat=r['lat'],lon=r['lon'],position_received_at=info['last_seen'])
            info['confidence']=r.get('confidence','odczyt PSK — bez MAC')
            for field in ('rssi','sf','bw'):
                if isinstance(r.get(field),(int,float)):info[field]=r[field]
            self.registry[key]=info
            self.save_registry()
        mc=str(r['mc_pubkey']).upper() if r.get('mc_type')=='ADVERT' and r.get('confidence')=='verified' and r.get('mc_pubkey') else None
        if mc and mc not in self.blocked:
            key=mc
            if len(key)!=64 or any(c not in '0123456789ABCDEF' for c in key):return False
            info=dict(self.registry.get(key,{}));info['proto']='meshcore'
            for field in ('mc_name','mc_role'):
                if r.get(field) is not None:info[field]=r[field]
            if isinstance(r.get('lat'),(int,float)) and isinstance(r.get('lon'),(int,float)) and -85<=r['lat']<=85 and -180<=r['lon']<=180 and (r['lat']!=0 or r['lon']!=0):
                info.update(lat=r['lat'],lon=r['lon'],position_received_at=r.get('received_at',time.time()))
            info['last_seen']=r.get('received_at',time.time());self.registry[key]=info
            info['advert_count']=int(info.get('advert_count',0))+1
            info['last_path']=' → '.join(hops(r)[0])
            for field in ('rssi','sf','bw'):
                if isinstance(r.get(field),(int,float)):info[field]=r[field]
            self.save_registry()
        self.records.append(dict(r));self.rebuild()
        return True
    def recent_routes(self):
        return [path for path,record in self.recent_route_records()]
    def relay_receptions(self,key):
        return sum(
            any(self.resolve(prefix)==key for prefix in hops(record)[0])
            for record in self.records
            if record.get('proto')=='meshcore' and self.visible(record)
        )
    def node_receptions(self,key,protocol,records=None):
        for record in reversed(self.records if records is None else records):
            if network(record)!=protocol or not self.visible(record):continue
            if protocol in CALL_NETWORKS:
                path=self.call_path(record)
                if path and path[0]==key:yield record,'Nadawca'
                elif key in path:yield record,'W ścieżce'
                continue
            if protocol=='meshtastic':
                if mt_key(record.get('from'))==key:yield record,'Nadawca'
                continue
            sender=str(record.get('from') or '')
            advert=str(record.get('mc_pubkey') or '').upper()
            sender_key=self.resolve(sender[3:]) if sender.startswith('MC:') else f'sender:{sender}' if sender else None
            verified_advert=record.get('mc_type')=='ADVERT' and record.get('confidence')=='verified'
            if (verified_advert and advert==key) or sender_key==key:
                yield record,'Nadawca'
            elif any(self.resolve(prefix)==key for prefix in hops(record)[0]):
                yield record,'W ścieżce'
    def recent_route_records(self):
        routes=[]
        for r in reversed(self.records):
            if not self.visible(r):continue
            path=self.route_path(r)
            if len(path)>1:routes.append((path,dict(r)))
            if len(routes)==4:break
        return routes
    def route_path(self,record):
        if not self.visible(record):return []
        if network(record) in CALL_NETWORKS:return self.call_path(record)
        source=record.get('from');pubkey=str(record.get('mc_pubkey','')).upper()
        if record.get('mc_type')=='ADVERT' and record.get('confidence')=='verified' and pubkey in self.registry:source='MC:'+pubkey
        path=[]
        if source:path.append(self.resolve(str(source)[3:]) if str(source).startswith('MC:') else 'sender:'+str(source))
        path.extend(self.resolve(prefix) for prefix in hops(record)[0])
        return [key for i,key in enumerate(path) if not i or key!=path[i-1]]
    def clear(self):
        # Clear the display without losing the persistent identity/GPS registry.
        self.records.clear();self.nodes={};self.edges={};self.path=[];self.resolved={}

class Panel(ttk.Frame):
    def __init__(self,parent,cache=True):
        from platform_paths import user_data
        super().__init__(parent,padding=10);self.model=Network(user_data()/'meshcore-nodes.json' if cache else None);self.positions={};self.zoom=1.;self.pan=[0.,0.];self.drag=None;self.hit={};self.edges_hit=[];self.pulses=deque(maxlen=30);self.paused=False;self.closed=False;self.tiles=None
        self.redraw_pending=True
        self.layout_steps=0
        self.tile_error=''
        # UX53-r30: downloaded offline map (Protomaps vector tiles) and smooth animated zoom.
        self.vtiles=None;self.vector_ready=None;self.anim=None;self.moving=False;self.view_bbox=None;self.offline_dialog=None
        bar=ttk.Frame(self,style='MapBar.TFrame',padding=4);self.header=bar;bar.pack(fill='x')
        self.expanded=False;self.on_expand=None;self.options_visible=False;self.options_before_expand=False;self.legend_visible=False;self.legend_before_expand=False
        picker,navigation,playback,drawers=(ttk.Frame(bar,style='MapBar.TFrame') for _ in range(4))
        self.history_controls=ttk.Frame(self,style='MapBar.TFrame')
        self.toolbar_groups=(picker,navigation,playback,drawers,self.history_controls)
        self.toolbar_rows=[ttk.Frame(bar,style='MapBar.TFrame') for _ in self.toolbar_groups]
        self.toolbar_layout=None
        self.options_button=ttk.Button(drawers,text='Opcje ▾',width=7,command=self.toggle_options,style='MapBar.TButton')
        self.legend_button=ttk.Button(drawers,text='Legenda ▾',width=8,command=self.toggle_legend,style='MapBar.TButton')
        self.expand_button=ttk.Button(drawers,text='Pełna mapa',width=10,command=self.toggle_expanded,style='MapBar.TButton')
        for button in (self.options_button,self.legend_button,self.expand_button):button.pack(side='left',padx=1)
        self.options=ttk.Frame(self,padding=(6,3))
        self.history_in_options=ttk.Frame(self.options,style='MapBar.TFrame')
        self.network_options=ttk.Frame(self.options)
        self.network_options.pack(fill='x')
        self.favorites_only=tk.BooleanVar(value=False)
        self.on_favorite=None
        route_options=ttk.Frame(self.options);route_options.pack(fill='x')
        node_options=ttk.Frame(self.options);node_options.pack(fill='x',pady=2)
        self.look_row=ttk.Frame(self.options);self.look_row.pack(fill='x',pady=2)
        ttk.Checkbutton(node_options,text='Tylko ulubione',variable=self.favorites_only,command=self.draw).pack(side='left')
        ttk.Button(node_options,text='Znajdź węzeł…',command=self.find_node).pack(side='left',padx=4)
        self.inet_setup(self.options,drawers)
        self.show_live_routes=tk.BooleanVar(value=True)
        ttk.Checkbutton(route_options,text='Trasy Live',variable=self.show_live_routes,command=self.draw).pack(side='left',padx=4)
        self.route_display=tk.StringVar(value='Wszystkie węzły')
        self.paused_routes=None
        self.add_route_picker(route_options).pack(side='left')
        known=[n for n in self.model.nodes.values() if isinstance(n.get('lat'),(int,float)) and isinstance(n.get('lon'),(int,float)) and -85<=n['lat']<=85 and -180<=n['lon']<=180 and (n['lat']!=0 or n['lon']!=0)]
        self.geo_center=(known[-1]['lat'],known[-1]['lon']) if known else (52.,19.);self.geo_span=2. if known else 5.
        self.mode=tk.StringVar(value='Mapa offline — Europa')
        self.add_map_picker(picker)
        self.zoom_out=ttk.Button(navigation,text='−',width=3,command=lambda:self.smooth_scale(1/1.4),style='MapBar.TButton')
        self.zoom_in=ttk.Button(navigation,text='+',width=3,command=lambda:self.smooth_scale(1.4),style='MapBar.TButton')
        fit_button=ttk.Button(navigation,text='Dopasuj',command=self.reset_view,style='MapBar.TButton')
        self.live_button=ttk.Button(playback,text='Live',width=8,command=self.resume_live,style='MainStart.TButton')
        self.pause_button=ttk.Button(playback,text='Pauza',width=5,command=self.pause,style='MapBar.TButton')
        for button in (self.zoom_out,self.zoom_in,fit_button,self.live_button,self.pause_button):button.pack(side='left',padx=1)
        ttk.Button(route_options,text='Graf bez GPS',command=self.show_graph).pack(side='left',padx=4)
        self.follow=tk.BooleanVar(value=True)
        ttk.Checkbutton(node_options,text='Centruj na GPS',variable=self.follow).pack(side='left')
        # Auto-zoom to the route (r27): new Live route, a route picked from history, a change of route mode.
        self.auto_zoom=tk.BooleanVar(value=map_pref('route_auto_zoom',True) is not False)
        self.auto_zoom_held=False;self.fit_job=None;self.fit_key=None
        ttk.Checkbutton(node_options,text='Auto-zoom do trasy',variable=self.auto_zoom,
                        command=lambda:(save_map_pref('route_auto_zoom',bool(self.auto_zoom.get())),self.auto_fit(force=True))).pack(side='left',padx=(8,0))
        # r31: Polish amateur repeaters on the map (przemienniki.eu + przemienniki.net); click = listen in Radio.
        self.show_repeaters=tk.BooleanVar(value=map_pref('map_repeaters',True) is not False)
        self.repeater_hits=[];self.on_tune=None
        ttk.Checkbutton(node_options,text='Przemienniki',variable=self.show_repeaters,
                        command=lambda:(save_map_pref('map_repeaters',bool(self.show_repeaters.get())),self.redraw_all())).pack(side='left',padx=(8,0))
        self.selected_record=None;self.route_records=[];self.selected_node=None
        self.last_packet='';self.new_packets=0
        self.on_frame=None;self.edge_records=[]
        self.route_choice=ttk.Combobox(self.options,state='readonly');self.route_choice.pack(fill='x',pady=4)
        self.route_choice.bind('<<ComboboxSelected>>',lambda e:self.choose_route())
        self.info=tk.StringVar(value='Czekam na odebrane pakiety.');self.info_label=ttk.Label(self.options,textvariable=self.info,style='MainMuted.TLabel');self.info_label.pack(anchor='w',pady=3)
        self.legend=ttk.Frame(self,style='MapBar.TFrame',padding=4);self.legend_buttons=[];self.legend_records=[]
        for column in (0,1):self.legend.columnconfigure(column,weight=1,uniform='route')
        self.legend_dots=[]
        for rank,color in enumerate(ROUTE_COLORS_DARK):
            tile=ttk.Frame(self.legend,style='MapBar.TFrame');tile.grid(row=rank//2,column=rank%2,sticky='ew',padx=3,pady=1)
            dot=tk.Canvas(tile,width=3,height=22,highlightthickness=0,bg=color);dot.pack(side='left',fill='y');self.legend_dots.append(dot)
            button=tk.Button(tile,text='Brak trasy',anchor='w',justify='left',relief='flat',bg='#eef4f5',fg='#203139',font=('Segoe UI',9),command=lambda rank=rank:self.pick_legend(rank))
            button.configure(wraplength=340);button.pack(anchor='w');self.legend_buttons.append(button)

        self.frame_button=ttk.Button(node_options,text='Ramka w tabeli',command=lambda:self.on_frame(self.selected_record) if self.on_frame and self.selected_record else None)
        self.frame_button.pack(side='left',padx=4)
        self.canvas=tk.Canvas(self,bg='#0f1022',height=400,highlightthickness=0);self.canvas.pack(fill='both',expand=True)
        # Route choice at a glance (UX53-r22): last route, three last, all nodes, or one from history.
        ttk.Label(self.history_controls,text='Trasa:',style='MapBar.TLabel').pack(side='left',padx=(2,3))
        self.route_buttons={}
        for caption,value in (('Ostatnia','Ostatnia trasa'),('3 ostatnie','3 ostatnie trasy'),('Wszystkie','Wszystkie węzły')):
            button=ttk.Button(self.history_controls,text=caption,width=len(caption),command=lambda value=value:self.set_route_display(value),style='MapBar.TButton')
            button.pack(side='left',padx=1);self.route_buttons[value]=button
        self.history_button=ttk.Button(self.history_controls,text='Z historii…',width=10,command=self.open_route_history,style='MapBar.TButton')
        self.history_button.pack(side='left',padx=1)
        # Opens the frame of the route shown in the description (was a button under the hop list).
        self.card_frame_button=ttk.Button(self.history_controls,text='Pokaż ramkę',width=11,style='MapBar.TButton',state='disabled',
                                          command=lambda:self.on_frame(self.card_record) if self.on_frame and self.card_record else None)
        self.card_frame_button.pack(side='left',padx=(1,6))
        self.route_display.trace_add('write',lambda *args:self.mark_route_buttons())
        self.mark_route_buttons()
        self.previous_route=ttk.Button(self.history_controls,text='‹',width=2,command=lambda:self.step_route(-1),state='disabled',style='MapBar.TButton')
        self.next_route=ttk.Button(self.history_controls,text='›',width=2,command=lambda:self.step_route(1),state='disabled',style='MapBar.TButton')
        self.previous_route.pack(side='left',padx=1)
        self.next_route.pack(side='left',padx=1)
        self.wrap_toolbar()
        bar.bind('<Configure>',self.wrap_toolbar)
        self.route_sidebar=ttk.Frame(self,padding=(6,0),width=310)
        # Fixed width: long hop names scroll inside the list instead of widening the panel.
        self.route_sidebar.pack_propagate(False)
        # Route card: what the packet is, its region, hops and contents, in plain words.
        self.card_record=None;self.card_visible=True
        card_bar=ttk.Frame(self.route_sidebar);card_bar.pack(fill='x')
        self.card_title=tk.StringVar(value='Trasa pakietu')
        ttk.Label(card_bar,textvariable=self.card_title,font=('Segoe UI',10,'bold')).pack(side='left')
        self.card_button=ttk.Button(card_bar,text='Ukryj opis',width=10,command=self.hide_card);self.card_button.pack(side='right')
        self.card_text=tk.StringVar(value='')
        # Hidden description (UX53-r38): a small button in the map corner brings it back; costs no toolbar room.
        self.card_restore=ttk.Button(self,text='◂ Pokaż opis',command=self.hide_card,style='MapBar.TButton')
        self.card_label=ttk.Label(self.route_sidebar,textvariable=self.card_text,wraplength=280,justify='left',padding=(0,4))
        self.card_label.pack(fill='x')
        ttk.Label(self.route_sidebar,text='Przeskoki wybranej trasy').pack(anchor='w')
        # Long node names scroll sideways instead of being cut (UX53-r22).
        self.relay_tree=ttk.Treeview(self.route_sidebar,columns=('hop','status','node'),show='headings',height=8)
        for column,title,width in [('hop','Nr',36),('status','Pozycja',72),('node','Węzeł (nazwa · skrót)',170)]:
            self.relay_tree.heading(column,text=title,anchor='w')
            self.relay_tree.column(column,width=width,minwidth=width,stretch=column=='node',anchor='w')
        relay_scroll=ttk.Scrollbar(self.route_sidebar,command=self.relay_tree.yview)
        self.relay_tree.configure(yscrollcommand=relay_scroll.set)
        ttk.Button(self.route_sidebar,text='Pokaż graf bez GPS',command=self.show_graph).pack(side='bottom',fill='x',pady=4)
        # Long names scroll by themselves (marquee), short ones stay still.
        self.relay_captions=[];self.marquee_step=0
        self.after(600,self.relay_marquee)
        relay_scroll.pack(side='right',fill='y')
        self.relay_tree.pack(side='left',fill='both',expand=True)
        self.relay_tree.bind('<Double-1>',self.inspect_relay)
        self.relay_tree.bind('<Return>',self.inspect_relay)
        self.relay_rows=[]
        self.canvas.bind('<Configure>',lambda e:self.draw())
        self.canvas.bind('<ButtonPress-1>',self.press);self.canvas.bind('<B1-Motion>',self.move);self.canvas.bind('<ButtonRelease-1>',self.select)
        from action_cursor import bind_canvas
        bind_canvas(self.canvas, lambda event: self.map_action(event) != (None,None))
        self.canvas.bind('<MouseWheel>',lambda e:self.smooth_scale(1.2 if e.delta>0 else 1/1.2))
        self.canvas.bind('<Button-4>',lambda e:self.scale(1.2));self.canvas.bind('<Button-5>',lambda e:self.scale(1/1.2))
        self.detail=tk.StringVar(value=GRAPH_DETAIL)
        self.detail_label=ttk.Label(self.options,textvariable=self.detail,wraplength=1000);self.detail_label.pack(fill='x',pady=3)
        self.node_card=ttk.Label(self,textvariable=self.detail,padding=(8,5),justify='left')
        self.node_frames_button=ttk.Button(self,text='Odebrane ramki węzła…',command=self.show_node_frames)
        self.signal_history_button=ttk.Button(self,text='Historia jakości odbioru…',command=lambda:self.show_node_frames(quality=True))
        self.favorite_button=ttk.Button(self,command=lambda:self.on_favorite(self.selected_node) if self.on_favorite else None)
        self.bind('<Configure>',self.wrap_details,add='+')
        self.map_background=None
        try:self.land=json.loads((Path(__file__).parent/'map-land.geojson').read_text(encoding='utf-8'))['features']
        except (OSError,ValueError):self.land=[]
        self.bind('<Destroy>',self.destroyed);self.after(80,self.tick)
    def wrap_toolbar(self,event=None):
        available=event.width-8 if event else self.winfo_reqwidth()
        rows=[];row=0;used=0
        for group in self.toolbar_groups:
            width=group.winfo_reqwidth()+4
            if used and used+width>available:
                row+=1;used=0
            rows.append(None if group is self.history_controls and row>=2 else row)
            used+=width
        if rows==self.toolbar_layout:return
        self.toolbar_layout=rows
        for group in self.toolbar_groups:group.pack_forget()
        for index,container in enumerate(self.toolbar_rows):
            if index in rows:container.pack(fill='x')
            else:container.pack_forget()
        if rows[-1] is None:self.history_in_options.pack(fill='x',pady=2)
        else:self.history_in_options.pack_forget()
        for group,index in zip(self.toolbar_groups,rows):
            host=self.history_in_options if index is None else self.toolbar_rows[index]
            group.pack(in_=host,side='left',padx=2,pady=1)
            group.lift()

    def wrap_details(self,event):
        width=max(200,event.width-30)
        self.info_label.configure(wraplength=width)
        self.detail_label.configure(wraplength=width)
        self.node_card.configure(wraplength=width)
        for button in self.legend_buttons:button.configure(wraplength=max(90,width//2-22))
    def add_map_picker(self, bar):
        picker=ttk.Combobox(bar,textvariable=self.mode,
                            values=('Mapa offline — Europa','Mapa ulic — OpenStreetMap','Graf sieci'),
                            state='readonly',width=22)
        picker.pack(side='left',padx=(0,4))
        picker.bind('<<ComboboxSelected>>',self.reset_view)
        # Map colours (UX53-r25): a grey or dark basemap lets coloured routes stand out.
        # In Opcje: on the toolbar it would add a row of buttons in narrow windows.
        self.map_look=tk.StringVar(value=load_map_look())
        ttk.Label(self.look_row,text='Kolory mapy:').pack(side='left')
        look=ttk.Combobox(self.look_row,textvariable=self.map_look,values=MAP_LOOKS,state='readonly',width=9)
        look.pack(side='left',padx=(4,6))
        ttk.Label(self.look_row,text='Szara lub Ciemna – trasy lepiej widać na mapie ulic',style='MainMuted.TLabel').pack(side='left')
        self.offline_button=ttk.Button(self.look_row,text='Mapa offline – pobierz…',command=self.open_offline_dialog)
        self.offline_button.pack(side='left',padx=(12,4))
        self.offline_status=tk.StringVar(value='')
        ttk.Label(self.look_row,textvariable=self.offline_status,style='MainMuted.TLabel').pack(side='left')
        self.refresh_offline_status()
        # Route colours (one per route), line width and the hop-by-hop animation (r26, user's choice).
        self.drag_job=self.zoom_job=self.anim_job=None;self.zoom_left=1.;self.zoom_steps=0
        self.shown_pan=[0.,0.];self.anim_key=None;self.anim_start=0.
        self.route_colors=load_route_colors()
        self.route_width=tk.IntVar(value=load_route_width())
        self.animate_routes=tk.BooleanVar(value=map_pref('route_animation',True) is not False)
        style_row=ttk.Frame(self.options);style_row.pack(fill='x',pady=2,after=self.look_row)
        ttk.Label(style_row,text='Kolory tras:').pack(side='left')
        self.color_buttons=[]
        for index,caption in enumerate(('Najnowsza','Poprzednia','2 wcześniej','3 wcześniej')):
            button=tk.Button(style_row,text=caption,relief='raised',bd=1,padx=6,font=('Segoe UI',9),
                             command=lambda index=index:self.pick_route_color(index))
            button.pack(side='left',padx=2);self.color_buttons.append(button)
        ttk.Button(style_row,text='Automatyczne',command=self.reset_route_colors).pack(side='left',padx=(6,10))
        ttk.Label(style_row,text='Grubość linii:').pack(side='left')
        width_label=ttk.Label(style_row,width=5)
        def width_changed(value):
            value=int(round(float(value)))
            if self.route_width.get()!=value:self.route_width.set(value)
            width_label.configure(text=f'{value} px')
        ttk.Scale(style_row,from_=1,to=6,orient='horizontal',length=110,variable=self.route_width,command=width_changed).pack(side='left',padx=4)
        width_label.configure(text=f'{self.route_width.get()} px');width_label.pack(side='left')
        def width_saved(*args):
            save_map_pref('route_width',int(self.route_width.get()));self.draw()
        self.route_width.trace_add('write',width_saved)
        ttk.Checkbutton(style_row,text='Animacja tras',variable=self.animate_routes,
                        command=lambda:(save_map_pref('route_animation',bool(self.animate_routes.get())),self.draw())).pack(side='left',padx=(10,0))
        look.bind('<<ComboboxSelected>>',lambda event:self.set_map_look(self.map_look.get()))
        self.look_picker=look
    def pick_route_color(self,index):
        from tkinter import colorchooser
        current=(self.route_colors or list(getattr(self,'legend_palette',None) or ROUTE_COLORS_DARK))[index]
        chosen=colorchooser.askcolor(color=current,parent=self,title=f'Kolor trasy: {self.color_buttons[index].cget("text")}')[1]
        if chosen:self.set_route_color(index,chosen)
    def set_route_color(self,index,color):
        colors=list(self.route_colors or getattr(self,'legend_palette',None) or ROUTE_COLORS_DARK)
        colors[index]=color.lower();self.route_colors=colors
        save_map_pref('route_colors',colors);self.draw()
    def reset_route_colors(self):
        self.route_colors=None;save_map_pref('route_colors',None);self.draw()
    def update_color_buttons(self,colors):
        for button,color in zip(self.color_buttons,colors):
            if button.cget('bg')!=color:
                r,g,b=(int(color[i:i+2],16) for i in (1,3,5))
                button.configure(bg=color,activebackground=color,fg='#000000' if r*.3+g*.59+b*.11>140 else '#ffffff')
    def set_map_look(self,value):
        if value not in MAP_LOOKS:return
        self.map_look.set(value);save_map_look(value)
        if self.tiles and hasattr(self.tiles,'set_look'):self.tiles.set_look(value)
        if self.vtiles:self.vtiles.set_look(value)
        self.background_signature=None
        self.draw()

    def vector_available(self):
        """Is a downloaded offline map present? Checked once, again after a download or removal."""
        if self.vector_ready is None:
            try:
                import offline_map
                self.vector_ready=offline_map.available()
            except Exception:
                self.vector_ready=False
        return self.vector_ready
    def is_tiled(self):
        mode=self.mode.get()
        return mode=='Mapa ulic — OpenStreetMap' or (mode=='Mapa offline — Europa' and self.vector_available())
    def tile_layer(self):
        """Tiles of the current map: OpenStreetMap from the internet or the downloaded offline map."""
        from map_tiles import Tiles,VectorSource
        if self.mode.get()=='Mapa ulic — OpenStreetMap':
            if self.tiles is None:
                self.tiles=Tiles();self.tiles.set_look(self.map_look.get())
            return self.tiles
        if self.vtiles is None:
            import offline_map
            self.vtiles=Tiles(offline_map.render_cache(),source=VectorSource(offline_map.Store(),offline_map.render_cache()))
            self.vtiles.set_look(self.map_look.get())
        return self.vtiles
    def offline_changed(self):
        """A download finished or an area was removed: start the offline map again with the new data."""
        if self.vtiles:self.vtiles.close()
        self.vtiles=None;self.vector_ready=None;self.background_signature=None
        self.refresh_offline_status();self.draw()
    def refresh_offline_status(self):
        try:
            import offline_map
            store=offline_map.Store()
            areas=store.areas() if store.exists() else []
            names=[a['name'] for a in areas if a.get('max_zoom',0)>offline_map.EUROPE[2]]
            text=('pobrana: '+', '.join(names)+f' ({offline_map.human(store.size())})') if names else ('pobrana: tylko ogólna Europa' if areas else 'nie pobrano – teraz uproszczone kontury')
            store.close()
        except Exception:
            text=''
        self.offline_status.set(text)
    def open_offline_dialog(self):
        from offline_map_ui import Dialog
        if self.offline_dialog and not self.offline_dialog.closed:
            self.offline_dialog.w.lift();return
        self.offline_dialog=Dialog(self,self.view_bbox if self.mode.get().startswith('Mapa') else None,self.offline_changed)
    def display_zoom(self,scale):
        """Tile level on screen; during an animation the in-between (fractional) level."""
        from map_tiles import exact_zoom,zoom
        a=self.anim
        if not a:return zoom(scale)
        exact=exact_zoom(scale)
        if abs(a['ze']-a['zs'])<1e-9:return a['ds']
        t=max(0.,min(1.,(exact-a['zs'])/(a['ze']-a['zs'])))
        return a['ds']+(a['de']-a['ds'])*t
    def begin_animation(self,scale_from,scale_to,end_level=None):
        """Tile maps zoom smoothly: tiles already on screen are scaled, sharp ones load after the move."""
        self.moving=True
        if not self.is_tiled():self.anim=None;return
        from map_tiles import exact_zoom,zoom
        shown=self.display_zoom(scale_from)
        base=self.anim['z0'] if self.anim else zoom(scale_from)
        end=end_level if end_level is not None else zoom(scale_to)
        self.anim=dict(zs=exact_zoom(scale_from),ze=exact_zoom(scale_to),ds=shown,de=end,z0=base)
    def end_animation(self):
        self.anim=None;self.moving=False
    def current_scale(self):
        w,h=max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height())
        return min(w,h)/self.geo_span*.75*self.zoom
    def toggle_options(self):
        self.options_visible=not self.options_visible
        if self.options_visible:self.options.pack(fill='x',after=self.header)
        else:self.options.pack_forget()
        self.options_button.configure(text='Opcje ▴' if self.options_visible else 'Opcje ▾')
    def toggle_legend(self):
        self.legend_visible=not self.legend_visible
        if self.legend_visible:self.legend.pack(fill='x',after=self.options if self.options_visible else self.header,pady=3)
        else:self.legend.pack_forget()
        self.legend_button.configure(text='Legenda ▴' if self.legend_visible else 'Legenda ▾')
    def set_expanded(self,value):
        if value==self.expanded:return
        self.expanded=value
        self.configure(padding=2 if value else 10)
        if value:
            self.options_before_expand=self.options_visible
            self.legend_before_expand=self.legend_visible
            if self.options_visible:self.toggle_options()
            if self.legend_visible:self.toggle_legend()
        else:
            if self.options_visible!=self.options_before_expand:self.toggle_options()
            if self.legend_visible!=self.legend_before_expand:self.toggle_legend()
        self.expand_button.configure(text='Wyjdź · Esc' if value else 'Pełna mapa')
    def toggle_expanded(self):
        value=not self.expanded
        if self.on_expand:self.on_expand(value)
        else:self.set_expanded(value)
    def destroyed(self,event):
        if event.widget is self:
            self.closed=True
            if self.tiles:self.tiles.close()
            if self.vtiles:self.vtiles.close()
            self.inet.stop()
    def feed(self,r,redraw=True):
        accepted=self.model.feed(r)
        if not self.model.visible(r):return
        if accepted:
            self.last_packet=f"{time.strftime('%H:%M:%S')} · {r.get('mc_type',r.get('proto','?'))} · {' → '.join(hops(r)[0]) or 'bez ścieżki'}"
            if self.selected_record is not None:
                self.new_packets+=1
                self.live_button.configure(text=f'Live ({self.new_packets})' if self.new_packets<100 else 'Live (99+)')
            self.route_records.append(dict(r));self.route_records=self.route_records[-300:]
            self.route_choice['values']=['Wszystkie ścieżki — Live']+[f"Fragment {v.get('capture','?')} · {v.get('mc_type',v.get('proto','?'))} · {' → '.join(hops(v)[0]) or 'bez ścieżki'}" for v in reversed(self.route_records)]
            if self.selected_record is None:self.route_choice.current(0)
            self.update_route_navigation()
        if accepted and not self.paused and self.follow.get():
            key=call_key(network(r),r.get('from')) if network(r) in CALL_NETWORKS else mt_key(r.get('from')) if r.get('proto')=='meshtastic' else str(r.get('mc_pubkey','')).upper()
            n=self.model.nodes.get(key,{})
            if isinstance(n.get('lat'),(int,float)) and isinstance(n.get('lon'),(int,float)) and -85<=n['lat']<=85 and -180<=n['lon']<=180 and (n['lat']!=0 or n['lon']!=0):
                self.geo_center=(n['lat'],n['lon']);self.geo_span=2.;self.pan=[0.,0.]
        if accepted:
            self.redraw_pending=True
            self.layout_steps=16
        if accepted and not self.paused and self.selected_record is None and self.route_limit():
            self.after_idle(self.auto_fit)
        if accepted and not self.paused:
            self.pulses.append((time.monotonic(),list(self.model.path)))
            if redraw and self.winfo_ismapped():
                if self.mode.get()=='Graf sieci':self.layout()
                self.draw()
    def choose_route(self):
        index=self.route_choice.current()
        if index>0:
            self.selected_record=self.route_records[-index];self.selected_node=None
            self.follow.set(False)
            self.reset_view()
        else:self.resume_live()
    def route_neighbors(self):
        records=self.route_records
        selected=self.selected_record
        if self.route_display.get()=='Ostatnia trasa':
            if selected is None:
                recent=self.visible_live_routes()
                if recent:selected=recent[0][1]
            navigable=lambda r:len(self.model.route_path(r))>1
        else:
            navigable=lambda r:bool(hops(r)[0])
        if selected is None:
            return next((r for r in reversed(records) if hops(r)[0]),None),None
        index=next((i for i in range(len(records)-1,-1,-1) if records[i]==selected),None)
        if index is None:
            # A selected frame can outlive the rolling history.
            return None,next((r for r in records if navigable(r)),None)
        older=next((records[i] for i in range(index-1,-1,-1) if navigable(records[i])),None)
        newer=next((records[i] for i in range(index+1,len(records)) if navigable(records[i])),None)
        return older,newer
    def update_route_navigation(self):
        older,newer=self.route_neighbors()
        self.previous_route.state(['!disabled'] if older is not None else ['disabled'])
        self.next_route.state(['!disabled'] if newer is not None else ['disabled'])
    def step_route(self,direction):
        older,newer=self.route_neighbors()
        record=older if direction<0 else newer
        if record is not None:
            self.pick_record(record)
    def filter_networks(self,values):
        self.model.set_networks(values)
        self.paused_routes=None
        self.selected_record=None;self.selected_node=None;self.pulses.clear();self.last_packet=''
        self.route_records=[dict(r) for r in self.model.records if self.model.visible(r)]
        self.route_choice['values']=['Wszystkie ścieżki — Live']+[f"Fragment {v.get('capture','?')} · {v.get('mc_type',v.get('proto','?'))} · {' → '.join(hops(v)[0]) or 'bez ścieżki'}" for v in reversed(self.route_records)]
        self.route_choice.current(0);self.new_packets=0;self.live_button.configure(text='Live')
        self.layout();self.draw()
    def resume_live(self):
        self.auto_zoom_held=False
        self.new_packets=0;self.live_button.configure(text='Live')
        self.selected_record=None;self.selected_node=None;self.route_choice.current(0) if self.route_records else self.route_choice.set('')
        if self.paused:
            self.pause()
            return
        if self.mode.get()=='Graf sieci':
            self.layout_steps=16
            self.layout()
        self.draw()
    def show_graph(self):
        self.mode.set('Graf sieci');self.reset_view()
    def find_node(self):
        dialog=tk.Toplevel(self)
        dialog.title('Znajdź węzeł')
        dialog.transient(self.winfo_toplevel())
        query=tk.StringVar()
        ttk.Label(dialog,text='Nazwa lub ID węzła').pack(anchor='w',padx=8,pady=(8,0))
        entry=ttk.Entry(dialog,textvariable=query)
        entry.pack(fill='x',padx=8,pady=4)
        results=ttk.Frame(dialog)
        results.pack(fill='both',expand=True,padx=8)
        rows=tk.Listbox(results,width=65,height=12,exportselection=False)
        scroll=ttk.Scrollbar(results,command=rows.yview)
        rows.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        rows.pack(fill='both',expand=True)
        keys=[]
        def refresh(*args):
            phrase=query.get().strip().casefold()
            keys.clear()
            rows.delete(0,'end')
            for key,node in sorted(self.model.nodes.items(),key=lambda pair:pair[1]['label'].casefold()):
                info=self.model.registry.get(key,{})
                if not any(phrase in str(value).casefold() for value in (key,node['label'],info.get('node_short',''))):
                    continue
                keys.append(key)
                label=LABELS.get(node['proto'],'Sieć nieznana')
                gps='GPS' if self.has_gps(key) else 'bez GPS'
                rows.insert('end',f"{node['label']} · {key} · {label} · {gps}")
            if keys:rows.selection_set(0)
            status.set(f'Wyniki: {len(keys)}')
        def choose(event=None):
            selection=rows.curselection()
            if selection and self.focus_node(keys[selection[0]]):dialog.destroy()
            elif selection:refresh()
        status=tk.StringVar()
        footer=ttk.Frame(dialog)
        footer.pack(fill='x',padx=8,pady=8)
        ttk.Label(footer,textvariable=status).pack(side='left')
        ttk.Button(footer,text='Pokaż węzeł',command=choose).pack(side='right')
        query.trace_add('write',refresh)
        rows.bind('<Double-1>',choose)
        dialog.bind('<Return>',choose)
        dialog.bind('<Escape>',lambda event:dialog.destroy())
        refresh()
        entry.focus_set()

    def focus_node(self,key):
        node=self.model.nodes.get(key)
        if node is None:return False
        if key not in self.model.favorites:self.favorites_only.set(False)
        self.follow.set(False)
        self.selected_record=None
        self.new_packets=0
        self.live_button.configure(text='Live')
        self.route_choice.current(0) if self.route_records else self.route_choice.set('')
        if self.has_gps(key):
            if self.mode.get()=='Graf sieci':self.mode.set('Mapa offline — Europa')
            self.geo_center=(node['lat'],node['lon'])
            self.pan=[0.,0.]
        else:
            self.mode.set('Graf sieci')
            self.layout_steps=0
            self.layout()
            x,y=self.positions[key]
            self.pan=[-x*self.zoom,-y*self.zoom]
        self.selected_node=key
        self.draw()
        return True

    def show_node_frames(self,*,quality=False):
        key=self.selected_node
        node=self.model.nodes.get(key)
        if not node:return
        receptions=list(self.model.node_receptions(key,node['proto']))
        if quality:
            receptions=[(record,relation) for record,relation in receptions
                        if any(signal_value(record,field)!='—' for field in ('rssi','snr'))]
        dialog=tk.Toplevel(self)
        title='Historia jakości odbioru' if quality else 'Odebrane ramki'
        dialog.title(f"{title} · {node['label']}")
        dialog.transient(self.winfo_toplevel())
        count=len(receptions)
        caption='Ramki z pomiarem' if quality else 'Powiązane ramki'
        ttk.Label(dialog,text=f'{caption}: {count} · wśród ostatnich maks. 300 odebranych').pack(anchor='w',padx=8,pady=8)
        if quality:
            note=('RSSI i SNR dotyczą sygnału odebranego przez SDR. Przy przekazanej ramce sygnał mógł pochodzić od repeatera. '
                  'Ostatni wpis ścieżki pokazano tam, gdzie jest dostępny.')
            ttk.Label(dialog,text=note,wraplength=760).pack(anchor='w',padx=8,pady=(0,8))
        body=ttk.Frame(dialog)
        body.pack(fill='both',expand=True,padx=8)
        columns=[('time','Czas',175),('type','Typ',110),('relation','Powiązanie',95),('capture','Fragment',65)]
        if quality:columns.extend([('rssi','RSSI',65),('snr','SNR [dB]',70),('last','Ostatni wpis trasy',170),('path','Trasa z ramki',240)])
        rows=ttk.Treeview(body,columns=[c[0] for c in columns],show='headings',selectmode='browse',height=10)
        for column,label,width in columns:
            rows.heading(column,text=label)
            rows.column(column,width=width)
        scroll=ttk.Scrollbar(body,command=rows.yview)
        rows.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        rows.pack(fill='both',expand=True)
        if quality:
            horizontal=ttk.Scrollbar(dialog,orient='horizontal',command=rows.xview)
            rows.configure(xscrollcommand=horizontal.set)
            horizontal.pack(fill='x',padx=8)
        for index,(record,relation) in enumerate(receptions):
            received=record.get('received_at')
            at=time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(received)) if quality and received else frame_time(record)
            values=(at,record.get('mc_type') or record.get('port_name') or node['proto'],relation,record.get('capture','—'))
            if quality:
                relays=self.model.relay_details(record)
                last='—'
                if relays:
                    _,prefix,label,_=relays[-1]
                    last=prefix if label==prefix else f'{label} · {prefix}'
                values+= (signal_value(record,'rssi'),signal_value(record,'snr'),last,identity(record)[1])
            rows.insert('','end',iid=str(index),values=values)
        def choose(event=None):
            selected=rows.selection()
            if selected and self.on_frame:
                dialog.destroy()
                self.on_frame(receptions[int(selected[0])][0])
        button=ttk.Button(dialog,text='Pokaż we wszystkich ramkach',command=choose)
        button.pack(anchor='e',padx=8,pady=8)
        if quality:
            export=ttk.Button(dialog,text='Zapisz CSV',command=lambda:self.export_quality(dialog,rows,columns))
            export.pack(anchor='e',padx=8,pady=(0,8))
            if not count:export.state(['disabled'])
        if count and self.on_frame:rows.selection_set('0')
        else:button.state(['disabled'])
        rows.bind('<Double-1>',choose)
        dialog.bind('<Return>',choose)
        dialog.bind('<Escape>',lambda event:dialog.destroy())

    def export_quality(self,dialog,rows,columns):
        target=filedialog.asksaveasfilename(parent=dialog,defaultextension='.csv',
                                            initialfile='historia-odbioru.csv',filetypes=[('CSV','*.csv')])
        if not target:return
        try:
            with open(target,'w',encoding='utf-8-sig',newline='') as output:
                writer=csv.writer(output,delimiter=';')
                writer.writerow(label for _,label,_ in columns)
                for row in rows.get_children():
                    values=[]
                    for column,_,_ in columns:
                        value=rows.set(row,column)
                        # Radio-derived text can be opened in a spreadsheet.
                        if column in ('type','last','path') and value.lstrip().startswith(('=','+','-','@')):
                            value="'"+value
                        values.append(value)
                    writer.writerow(values)
        except OSError as error:
            messagebox.showerror('Zapis CSV',f'Nie udało się zapisać historii odbioru.\n{error}',parent=dialog)

    def set_records(self,records):
        if records:
            if self.selected_record==records[0]:return
            self.selected_record=dict(records[0]);self.selected_node=None;self.follow.set(False)
            self.route_choice.set(f"Wybrana ramka {records[0].get('capture','?')} · {' → '.join(hops(records[0])[0]) or 'bez ścieżki'}")
            self.reset_view();self.draw()
    def clear(self):
        self.paused_routes=None
        self.model.clear();self.positions.clear();self.pulses.clear();self.selected_record=None;self.selected_node=None;self.route_records.clear();self.route_choice['values']=[];self.route_choice.set('')
        self.last_packet='';self.new_packets=0;self.live_button.configure(text='Live')
        self.detail.set('Widok wyczyszczony.');self.draw()
    def refresh_registry(self):
        self.selected_node=None
        self.paused_routes=self.model.recent_route_records() if self.paused else None
        self.pulses.clear()
        if self.mode.get()=='Graf sieci':
            self.layout_steps=16
            self.layout()
        self.draw()
    def pause(self):
        self.paused_routes=self.model.recent_route_records() if not self.paused else None
        self.paused=not self.paused;self.pulses.clear();self.pause_button.configure(text='Wznów' if self.paused else 'Pauza')
        if not self.paused:
            if self.route_limit()==1:
                self.resume_live()
                return
            if self.mode.get()=='Graf sieci':self.layout()
            self.draw()
    def reset_view(self,event=None):
        self.auto_zoom_held=False;self.cancel_fit()
        if self.mode.get()=='Graf sieci':
            self.layout_steps=16
            self.layout()
        self.pan=[0.,0.];self.zoom=1.
        located=[n for key,n in self.model.nodes.items()
                 if position(n) and (self.selected_record or not self.favorites_only.get() or key in self.model.favorites)]
        if self.selected_record:
            keys=self.model.route_path(self.selected_record)
            selected=[self.model.nodes[k] for k in keys if k in self.model.nodes and self.model.nodes[k] in located]
            if selected:located=selected
        elif self.route_limit():
            keys={key for path,_ in self.visible_live_routes() for key in path}
            located=[self.model.nodes[key] for key in keys if self.has_gps(key)]
        if self.mode.get().startswith('Mapa') and located:
            lat=(min(n['lat'] for n in located)+max(n['lat'] for n in located))/2
            lon=(min(n['lon'] for n in located)+max(n['lon'] for n in located))/2
            self.geo_center=(lat,lon)
            self.geo_span=max([2.]+[abs(n['lat']-lat)*2 for n in located]+[abs(n['lon']-lon)*2 for n in located])
        if self.mode.get()=='Graf sieci' and self.positions:
            xs=[p[0] for p in self.positions.values()];ys=[p[1] for p in self.positions.values()]
            self.zoom=min(self.canvas.winfo_width()/max(200,max(xs)-min(xs)+100),self.canvas.winfo_height()/max(200,max(ys)-min(ys)+100))*.8
            self.pan=[-(max(xs)+min(xs))/2*self.zoom,-(max(ys)+min(ys))/2*self.zoom]
        self.draw()
    def scale(self,factor):
        # Convert the panned viewport to a geographic center before changing scale.
        # Keeping a pixel offset across zoom levels moves the displayed location.
        if self.mode.get().startswith('Mapa'):
            lat,lon=self.geo_center
            if self.is_tiled():
                from map_tiles import world,location
                scale=min(self.canvas.winfo_width(),self.canvas.winfo_height())/self.geo_span*.75*self.zoom
                level=self.display_zoom(scale);z=math.floor(level);f=2**(level-z);x,y=world(lat,lon,z)
                self.geo_center=location(x-self.pan[0]/f,y-self.pan[1]/f,z)
            else:
                scale=min(self.canvas.winfo_width(),self.canvas.winfo_height())/self.geo_span*.75*self.zoom
                self.geo_center=(lat+self.pan[1]/max(scale,.001),lon-self.pan[0]/max(scale,.001))
            self.pan=[0.,0.];self.drag=None
        self.zoom=max(.2,min(500,self.zoom*factor));self.draw()
    def press(self,e):self.drag=(e.x,e.y,list(self.pan));self.shown_pan=list(self.pan)
    def move(self,e):
        if self.drag:
            if abs(e.x-self.drag[0])+abs(e.y-self.drag[1])>6:
                self.follow.set(False);self.auto_zoom_held=True;self.cancel_fit()
            self.pan=[self.drag[2][0]+e.x-self.drag[0],self.drag[2][1]+e.y-self.drag[1]]
            # Smooth dragging: shift what is drawn at once, redraw the full map at most ~12 times a second.
            dx,dy=self.pan[0]-self.shown_pan[0],self.pan[1]-self.shown_pan[1]
            if dx or dy:
                self.canvas.move('all',dx,dy);self.shown_pan=list(self.pan)
                self.hit={k:(x+dx,y+dy) for k,(x,y) in self.hit.items()}
            if self.drag_job is None:self.drag_job=self.after(80,self.drag_redraw)
    def drag_redraw(self):
        self.drag_job=None
        if not self.closed:self.draw()
    def smooth_scale(self,factor,steps=6):
        """Zoom in small steps (wheel, + and −); instant when the map is not on screen."""
        self.auto_zoom_held=True;self.cancel_fit()   # the user zooms: auto-zoom waits for Live or Dopasuj
        if not self.winfo_viewable():return self.scale(factor)
        if self.zoom_job is not None:
            self.after_cancel(self.zoom_job);factor*=self.zoom_left
        if self.mode.get().startswith('Mapa'):
            before=self.current_scale();after=before*max(.2,min(500,self.zoom*factor))/self.zoom
            self.begin_animation(before,after)
            if self.anim and self.anim['de']!=round(self.anim['ds']):steps=max(steps,10)   # a new tile level: a little longer
        self.zoom_left=factor;self.zoom_steps=steps;self.zoom_frame()
    def zoom_frame(self):
        self.zoom_job=None
        if self.closed:return
        step=self.zoom_left**(1/max(1,self.zoom_steps))
        self.zoom_left/=step;self.zoom_steps-=1
        more=self.zoom_steps>0 and abs(math.log(self.zoom_left))>1e-4
        if not more:self.end_animation()        # last frame: normal drawing, sharp tiles requested
        self.scale(step)
        if more:self.zoom_job=self.after(16,self.zoom_frame)
    def route_fit_target(self):
        """Centre and span (degrees) that show the picked route or the visible Live routes; None without positions."""
        if self.selected_record is not None:keys=self.model.route_path(self.selected_record)
        elif self.route_limit():keys=[key for path,_ in self.visible_live_routes() for key in path]
        else:return None
        located=[self.model.nodes[key] for key in dict.fromkeys(keys) if key in self.model.nodes and self.has_gps(key)]
        if not located:return None
        south,north=min(n['lat'] for n in located),max(n['lat'] for n in located)
        west,east=min(n['lon'] for n in located),max(n['lon'] for n in located)
        center=((south+north)/2,(west+east)/2)
        # Longitude degrees are shorter away from the equator; keep a margin around the route.
        span=max(.04,(north-south)*1.5,(east-west)*math.cos(math.radians(center[0]))*1.5)
        return center,span,tuple(sorted(dict.fromkeys(keys)))
    def auto_fit(self,force=False):
        """Fly to the route: about 0.4 s from the current view (geographic maps only)."""
        if self.closed or not self.auto_zoom.get() or not self.mode.get().startswith('Mapa') or not self.winfo_viewable():return
        if self.auto_zoom_held and not force:return
        if force:self.auto_zoom_held=False
        target=self.route_fit_target()
        if target is None:return
        center,span,key=target
        if key==self.fit_key and not force:return
        self.fit_key=key;self.cancel_fit()
        w,h=max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height())
        base=min(w,h)/self.geo_span*.75
        start=self.view_center or self.geo_center
        zoom_from=self.zoom;zoom_to=max(.2,min(500,(min(w,h)/span*.75)/base))
        end_level=None
        if self.is_tiled():
            # Tile maps show whole levels: end exactly on the level that still fits the route (no jump at the end).
            from map_tiles import exact_zoom,scale_of
            end_level=max(1,min(18,math.floor(exact_zoom(base*zoom_to)+1e-6)))
            zoom_to=max(.2,min(500,scale_of(end_level)/base))
        self.pan=[0.,0.];self.geo_center=start
        self.begin_animation(base*zoom_from,base*zoom_to,end_level)
        frames=12
        def frame(index=1):
            self.fit_job=None
            if self.closed:return
            t=index/frames;t=t*t*(3-2*t)   # ease in-out
            self.geo_center=(start[0]+(center[0]-start[0])*t,start[1]+(center[1]-start[1])*t)
            self.zoom=zoom_from*(zoom_to/zoom_from)**t;self.pan=[0.,0.]
            if index>=frames:self.end_animation()
            self.draw()
            if index<frames:self.fit_job=self.after(33,lambda:frame(index+1))
        frame()
    def cancel_fit(self):
        if getattr(self,'fit_job',None) is not None:
            self.after_cancel(self.fit_job);self.fit_job=None
        if getattr(self,'zoom_job',None) is None:self.end_animation()
    def route_progress(self,record,count):
        """How many segments of the animated route are drawn (fractional); schedules the next frame."""
        if not count or not self.animate_routes.get() or not self.winfo_viewable():return float(count)
        key=(record.get('raw_hex'),record.get('received_at'),record.get('capture'))
        now=time.monotonic()
        if key!=self.anim_key:self.anim_key=key;self.anim_start=now
        shown=(now-self.anim_start)/min(.45,2.4/count)
        if shown<count and self.anim_job is None:self.anim_job=self.after(30,self.anim_frame)
        return min(float(count),shown)
    def anim_frame(self):
        self.anim_job=None
        if not self.closed and not self.drag:self.draw()
        elif not self.closed:self.anim_job=self.after(30,self.anim_frame)
    def map_action(self,e):
        distance,key=min((((x-e.x)**2+(y-e.y)**2,key) for key,(x,y) in self.hit.items()),default=(400,None))
        if distance<400:
            return key,None
        candidates=[]
        for index,((a,b),x1,y1,x2,y2) in enumerate(self.edges_hit):
            dx,dy=x2-x1,y2-y1;t=max(0,min(1,((e.x-x1)*dx+(e.y-y1)*dy)/max(1,dx*dx+dy*dy)))
            if (e.x-x1-t*dx)**2+(e.y-y1-t*dy)**2<64:
                if index<len(self.edge_records):
                    rank,record=self.edge_records[index];candidates.append(((e.x-x1-t*dx)**2+(e.y-y1-t*dy)**2,rank,record))
        return None,min(candidates,key=lambda value:value[:2])[2] if candidates else None
    def redraw_all(self):
        self.background_signature=None;self.draw()
    def draw_repeaters(self,c,xy,w,h,dark):
        """Triangles: green 2 m, blue 70 cm, grey other bands; hollow = digital only. Calls when there is room."""
        self.repeater_hits=[]
        if not self.show_repeaters.get():return
        try:
            import station_data
            rows=station_data.repeater_rows()
        except Exception:
            return
        shown=[]
        for row in rows:
            if row.get('lat') is None:continue
            x,y=xy(row['lat'],row['lon'])
            if -10<=x<=w+10 and -10<=y<=h+10:shown.append((x,y,row))
        colors={'Przemienniki 2 m':'#3fbf5f','Przemienniki 70 cm':'#4a90ff'}
        calls=len(shown)<=60
        for x,y,row in shown:
            color=colors.get(row['group'],'#a0a4ab')
            points=(x,y-6,x-5,y+4,x+5,y+4)
            c.create_polygon(points,fill='' if row.get('digital') else color,outline=color,width=1.5,tags='live')
            if calls:
                c.create_text(x+7,y,anchor='w',text=row['callsign'],fill=color,font=('Segoe UI',7),tags='live')
            self.repeater_hits.append((x,y,row))
    def repeater_menu(self,e,row):
        """Small menu at the repeater: what it is and 'Słuchaj w Radio'."""
        menu=tk.Menu(self,tearoff=False)
        menu.add_command(label=f"{row['name']} · {row['frequency']/1e6:.4f} MHz",state='disabled')
        for line in (row['kind'][i:i+70] for i in range(0,len(row['kind']),70)):
            menu.add_command(label=line,state='disabled')
        menu.add_separator()
        listen='Pokaż w Radio (cyfrowy – tylko widmo)' if row.get('digital') else 'Słuchaj w Radio (NFM)'
        menu.add_command(label=listen,command=lambda:self.on_tune and self.on_tune(row),
                         state='normal' if self.on_tune else 'disabled')
        menu.add_command(label=f"Źródło: {row['source']}",command=lambda:__import__('webbrowser').open_new_tab(row['url']))
        menu.tk_popup(e.x_root,e.y_root)
        return menu
    def select(self,e):
        dragged=self.drag and abs(e.x-self.drag[0])+abs(e.y-self.drag[1])>6
        self.drag=None
        if dragged:
            if self.drag_job is not None:self.after_cancel(self.drag_job);self.drag_job=None
            self.draw();return
        node,record=self.map_action(e)
        if node is None and self.repeater_hits:
            distance,index=min(((x-e.x)**2+(y-e.y)**2,i) for i,(x,y,_) in enumerate(self.repeater_hits))
            if distance<64:
                self.repeater_menu(e,self.repeater_hits[index][2]);return
        if node is None and record is None and self.inet_hit:
            distance,index=min(((x-e.x)**2+(y-e.y)**2,i) for i,(x,y,_) in enumerate(self.inet_hit))
            if distance<100:
                self.selected_inet=self.inet_hit[index][2];self.selected_node=None
                self.draw();return
        if self.selected_inet:
            self.selected_inet=None
            if node is None and record is None:self.draw()
        if node is not None:
            self.selected_node=node
            self.draw()
        elif record is not None:self.pick_record(record)
        elif self.selected_node:
            self.selected_node=None
            self.draw()
    def pick_record(self,record):
        self.selected_record=dict(record);self.selected_node=None;self.follow.set(False)
        matches=[i for i,r in enumerate(reversed(self.route_records),1) if r==record]
        if matches:self.route_choice.current(matches[0])
        if self.mode.get()=='Graf sieci':
            self.layout_steps=16
            self.layout()
        self.draw()
        self.auto_fit(force=True)
    def pick_legend(self,rank):
        if rank<len(self.legend_records):self.pick_record(self.legend_records[rank])
    def route_caption(self,path,record):
        try:at=time.strftime('%H:%M:%S',time.localtime(float(record['received_at'])))
        except (KeyError,ValueError,TypeError,OverflowError):at='czas —'
        missing=[key.removeprefix('hash:')[:8] for key in path if not self.has_gps(key)]
        gps='GPS: pełna ścieżka' if not missing else 'Brak GPS / jednoznacznego ID: '+', '.join(missing[:5])+('…' if len(missing)>5 else '')
        return f"{at} · {record.get('mc_type',record.get('proto','?'))} · ramka {record.get('capture','—')}\n{gps}"
    def has_gps(self,key):
        n=self.model.nodes.get(key,{})
        return isinstance(n.get('lat'),(float,int)) and isinstance(n.get('lon'),(float,int)) and -85<=n['lat']<=85 and -180<=n['lon']<=180 and (n['lat']!=0 or n['lon']!=0)
    def add_route_picker(self,parent):
        picker=ttk.Combobox(parent,textvariable=self.route_display,values=('Wszystkie węzły','3 ostatnie trasy','Ostatnia trasa'),state='readonly',width=17)
        picker.bind('<<ComboboxSelected>>',lambda event:self.refresh_route_visibility())
        return picker

    def relay_marquee(self):
        """Scroll hop names wider than their column, a step every 0.2 s with a pause at the start."""
        if self.closed:return
        try:
            if self.relay_captions and self.route_sidebar.winfo_ismapped():
                from tkinter import font as tkfont
                measure=tkfont.nametofont('TkDefaultFont').measure
                room=max(40,int(self.relay_tree.column('node','width'))-14)
                self.marquee_step+=1
                for iid,caption in zip(self.relay_tree.get_children(),self.relay_captions):
                    self.relay_tree.set(iid,'node',marquee_text(caption,self.marquee_step) if measure(caption)>room else caption)
            self.after(200,self.relay_marquee)
        except tk.TclError:pass
    def show_route_card(self):
        return self.card_visible
    def show_card_state(self,visible):
        self.card_visible=visible
        self.card_button.configure(text='Ukryj opis' if visible else 'Pokaż opis')
    def hide_card(self):
        self.show_card_state(not self.card_visible)
        self.draw()
    def set_route_display(self,value):
        self.show_card_state(True)
        self.route_display.set(value)
        if self.selected_record is not None:self.resume_live()
        self.refresh_route_visibility()
        self.auto_fit(force=True)
    def mark_route_buttons(self):
        # A frame picked from history (or the table) wins over the live choice.
        picked=getattr(self,'selected_record',None) is not None
        current=None if picked else self.route_display.get()
        buttons=[*self.route_buttons.items(),('history',self.history_button)]
        if picked:current='history'
        for value,button in buttons:
            style='MapBarActive.TButton' if value==current else 'MapBar.TButton'
            try:
                if button.cget('style')!=style:button.configure(style=style)
            except tk.TclError:pass
    def update_card(self,record,relay_rows,geo):
        if self.card_visible!=bool(self.card_label.winfo_manager()):
            if self.card_visible:self.card_label.pack(fill='x',after=self.card_label.master.winfo_children()[0])
            else:self.card_label.pack_forget()
        if record is None:
            if self.card_text.get():self.card_text.set('')
            return
        names=[label if label==prefix else f'{label} ({prefix})' for _,prefix,label,_ in relay_rows]
        missing=[prefix for key,prefix,_,_ in relay_rows if geo and key not in self.hit]
        try:region=region_label(dict(record))
        except (KeyError,TypeError,ValueError):region='—'
        heading=('Wybrana ramka' if self.selected_record is not None else 'Ostatnia trasa · Live')
        if self.card_title.get()!=heading:self.card_title.set(heading)
        text=packet_describe.card(record,names,region,missing)
        if self.card_text.get()!=text:self.card_text.set(text)
    def open_route_history(self):
        """Pick one route from the received history and show it on the map."""
        records=[r for r in reversed(self.route_records)]
        dialog=tk.Toplevel(self);dialog.title('Trasy z historii');dialog.transient(self.winfo_toplevel())
        dialog.geometry('860x440')
        only_paths=tk.BooleanVar(value=True)
        top=ttk.Frame(dialog,padding=(8,8,8,0));top.pack(fill='x')
        ttk.Label(top,text='Kliknij dwukrotnie pakiet, aby pokazać jego trasę na mapie.').pack(side='left')
        ttk.Checkbutton(top,text='Tylko pakiety ze ścieżką',variable=only_paths,command=lambda:fill()).pack(side='right')
        body=ttk.Frame(dialog,padding=8);body.pack(fill='both',expand=True)
        tree=ttk.Treeview(body,columns=('time','kind','hops','path','text'),show='headings',selectmode='browse')
        for column,title,width in (('time','Czas',70),('kind','Pakiet',150),('hops','Skoki',50),('path','Ścieżka',260),('text','Treść',300)):
            tree.heading(column,text=title);tree.column(column,width=width,minwidth=40,stretch=column in ('path','text'))
        scroll=ttk.Scrollbar(body,command=tree.yview);tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');tree.pack(side='left',fill='both',expand=True)
        shown=[]
        def fill():
            tree.delete(*tree.get_children());shown.clear()
            for record in records:
                path=hops(record)[0]
                if only_paths.get() and len(self.model.route_path(record))<2 and not path:continue
                shown.append(record)
                text=packet_describe.content(record).replace('\n',' ')
                tree.insert('','end',iid=str(len(shown)-1),values=(packet_describe.when(record),packet_describe.title(record),len(path),
                            ' → '.join(path) or '—',text[:120] or '—'))
            if shown:tree.selection_set('0');tree.focus('0')
        def choose(event=None):
            selected=tree.selection()
            if not selected:return
            record=shown[int(selected[0])]
            dialog.destroy()
            self.show_card_state(True)
            self.pick_record(record)
        tree.bind('<Double-1>',choose);tree.bind('<Return>',choose)
        actions=ttk.Frame(dialog,padding=(8,0,8,8));actions.pack(fill='x')
        ttk.Button(actions,text='Pokaż na mapie',command=choose,style='Accent.TButton').pack(side='left')
        ttk.Button(actions,text='Zamknij',command=dialog.destroy).pack(side='right')
        dialog.bind('<Escape>',lambda event:dialog.destroy())
        fill()
        return dialog
    def route_limit(self):
        return {'3 ostatnie trasy':3,'Ostatnia trasa':1}.get(self.route_display.get())

    def visible_live_routes(self):
        routes=self.paused_routes if self.paused_routes is not None else self.model.recent_route_records()
        return routes[:self.route_limit()]

    def refresh_route_visibility(self):
        if self.mode.get()=='Graf sieci':self.layout()
        self.draw()

    def layout(self):
        route=self.model.route_path(self.selected_record) if self.selected_record else None
        paths=[route] if route is not None else [path for path,_ in self.visible_live_routes()] if self.route_limit() else None
        keys=list(dict.fromkeys(key for path in paths for key in path)) if paths is not None else list(self.model.nodes)
        visible=set(keys)
        for key in keys:
            if key not in self.positions:
                h=int.from_bytes(hashlib.sha256(key.encode()).digest()[:4],'big');angle=(h%360)*math.pi/180;radius=80+(h//360)%250
                self.positions[key]=[radius*math.cos(angle),radius*math.sin(angle)]
        for key in list(self.positions):
            if key not in visible:self.positions.pop(key)
        # Spring layout capped to keep GUI work bounded during heavy reception.
        if len(keys)>150:return
        delta={k:[0.,0.] for k in keys}
        for i,a in enumerate(keys):
            for b in keys[i+1:]:
                dx=self.positions[a][0]-self.positions[b][0];dy=self.positions[a][1]-self.positions[b][1];d=max(25,math.hypot(dx,dy));f=min(3,1500/d**2)
                for j,v in enumerate((dx/d*f,dy/d*f)):delta[a][j]+=v;delta[b][j]-=v
        visible_edges=(edge for path in paths for edge in zip(path,path[1:])) if paths is not None else self.model.edges
        for a,b in visible_edges:
            if a not in self.positions or b not in self.positions:continue
            dx=self.positions[b][0]-self.positions[a][0];dy=self.positions[b][1]-self.positions[a][1];d=max(1,math.hypot(dx,dy));f=(d-130)*.015
            for j,v in enumerate((dx/d*f,dy/d*f)):delta[a][j]+=v;delta[b][j]-=v
        for k in keys:
            for j in (0,1):self.positions[k][j]+=max(-4,min(4,delta[k][j]-self.positions[k][j]*.002))
    def inspect_relay(self,event=None):
        selected=self.relay_tree.selection()
        if not selected or not self.card_record:
            return
        key,prefix,_,_=self.relay_rows[self.relay_tree.index(selected[0])]
        if not key.startswith('hash:'):
            if self.on_frame:self.on_frame(self.card_record)
            return
        matches=self.model.relay_matches(prefix)
        if not matches:
            if self.on_frame:self.on_frame(self.card_record)
            return
        window=tk.Toplevel(self)
        window.title(f'Węzły pasujące do skrótu {prefix}')
        listing=tk.Listbox(window,width=85,height=min(12,len(matches)))
        listing.pack(fill='both',expand=True,padx=8,pady=8)
        for candidate in matches:
            info=self.model.registry[candidate]
            gps='GPS' if position(info) else 'brak GPS'
            listing.insert('end',f'{name(info,candidate)} · {candidate} · {gps}')

    def draw(self):
        if self.closed:return
        self.update_route_navigation()
        self.redraw_pending=False
        self.mark_route_buttons()
        c=self.canvas;w,h=c.winfo_width(),c.winfo_height();geo=self.mode.get().startswith('Mapa');online=self.mode.get()=='Mapa ulic — OpenStreetMap';self.hit={};self.edges_hit=[];self.edge_records=[]
        vector=geo and not online and self.vector_available();tiled=online or vector
        light=palette() is LIGHT
        look=self.map_look.get()
        if vector:light=look!='Ciemna'
        if look=='Ciemna' and not online:light=False
        background=('#cde7eb' if geo else '#eef8f7') if light else '#0f1022'
        if light and look=='Szara' and not online:background='#d9dcdf' if geo else '#eef0f2'
        if vector:
            from vector_render import LOOKS
            background=LOOKS.get(look,LOOKS['Ciemna'])['land']
        if background!=self.map_background:
            c.configure(background=background)
            self.map_background=background
        land,grid,labels=('#eef2e7','#98b7ba','#426269') if light else ('#20394c','#36546b','#a5aec5')
        if light and look=='Szara':land,grid,labels=('#f1f2f3','#b4b9be','#4a5056')
        selected_path=[]
        if self.selected_record:
            selected_path=self.model.route_path(self.selected_record)
        only_route_nodes=self.route_limit() is not None and self.selected_record is None
        only_favorites=self.favorites_only.get() and self.selected_record is None and not only_route_nodes
        recent=self.model.recent_route_records()
        if only_route_nodes:recent=self.visible_live_routes()
        route_nodes={key for path,_ in recent for key in path} if only_route_nodes else None
        # The card follows the picked frame, or the newest route in "Ostatnia" / "3 ostatnie".
        focus=self.selected_record
        if focus is None and only_route_nodes and recent and self.show_route_card():focus=recent[0][1]
        self.card_record=focus
        relay_rows=self.model.relay_details(focus) if focus else []
        if relay_rows!=self.relay_rows:
            self.relay_rows=relay_rows
            self.relay_tree.delete(*self.relay_tree.get_children())
            self.relay_captions=[];self.marquee_step=0
            for number,(_,prefix,label,status) in enumerate(relay_rows,1):
                caption=prefix if label==prefix else f'{label} · {prefix}'
                self.relay_captions.append(caption)
                self.relay_tree.insert('','end',values=(number,short_status(status),caption))
        self.card_frame_button.state(['!disabled'] if focus is not None and self.on_frame else ['disabled'])
        sidebar=bool(relay_rows) or (focus is not None and self.card_visible)
        if sidebar and not self.route_sidebar.winfo_manager():
            self.route_sidebar.pack(side='right',fill='y',before=c)
        elif not sidebar and self.route_sidebar.winfo_manager():
            self.route_sidebar.pack_forget()
        restore=(not self.card_visible and not sidebar
                 and (self.selected_record is not None or (only_route_nodes and bool(recent))))
        if restore and not self.card_restore.winfo_manager():
            self.card_restore.place(in_=c,relx=1.0,x=-8,y=8,anchor='ne');self.card_restore.lift()
        elif not restore and self.card_restore.winfo_manager():
            self.card_restore.place_forget()
        self.frame_button.state(['!disabled'] if self.selected_record and self.on_frame else ['disabled'])
        if geo:
            located={k:n for k,n in self.model.nodes.items() if isinstance(n.get('lat'),(int,float)) and isinstance(n.get('lon'),(int,float)) and -85<=n['lat']<=85 and -180<=n['lon']<=180 and (n['lat']!=0 or n['lon']!=0)}
            # A route or a node picked in the table can reference entries beyond the graph's drawing limit.
            requested=set(selected_path) if self.selected_record else {key for path,_ in recent for key in path}
            if self.selected_node:requested.add(self.selected_node)
            for key in requested-located.keys():
                info=self.model.registry.get(key)
                if info and self.model.visible(info) and position(info):
                    located[key]=self.model.node_details(key,key,info)
            # A selected route must not display unrelated cached repeaters as its hops.
            if self.selected_record:located={k:n for k,n in located.items() if k in selected_path}
            elif route_nodes is not None:located={k:n for k,n in located.items() if k in route_nodes}
            lat,lon=self.geo_center
            scale=min(w,h)/self.geo_span*.75*self.zoom
            xy=lambda la,lo:(w/2+(lo-lon)*scale+self.pan[0],h/2-(la-lat)*scale+self.pan[1])
            layer=None
            if tiled:
                from map_tiles import world,location
                layer=self.tile_layer()
                if layer.update(tk):self.background_signature=None
                self.tile_error=layer.error
                level=self.display_zoom(scale)
                z=self.anim['z0'] if self.anim else round(level);f=2**(level-z)
                ox,oy=world(lat,lon,z);center=location(ox-self.pan[0]/f,oy-self.pan[1]/f,z);span_px=256*2**z
                def xy(la,lo):
                    px,py=world(la,lo,z)
                    return w/2+((px-ox+span_px/2)%span_px-span_px/2)*f+self.pan[0],h/2+(py-oy)*f+self.pan[1]
                corners=[location(ox+(sx-w/2-self.pan[0])/f,oy+(sy-h/2-self.pan[1])/f,z) for sx,sy in ((0,0),(w,h))]
                self.view_bbox=(corners[0][1],corners[1][0],corners[1][1],corners[0][0])
            else:
                self.view_bbox=(lon-(w/2+self.pan[0])/scale,lat-(h/2-self.pan[1])/scale,lon+(w/2-self.pan[0])/scale,lat+(h/2+self.pan[1])/scale)
            view=center if tiled else (lat+self.pan[1]/scale,lon-self.pan[0]/scale)
            self.view_center=(max(-85.,min(85.,view[0])),(view[1]+180)%360-180)
            signature=(w,h,lat,lon,scale,tuple(self.pan),online,vector,light,bool(self.anim))
            changed=signature!=getattr(self,'background_signature',None);self.background_signature=signature
            c.delete('all' if changed else 'live')
            for feature in (self.land if changed and not (tiled and self.anim) else []):
                g=feature['geometry'];polys=g['coordinates'] if g['type']=='MultiPolygon' else [g['coordinates']]
                for poly in polys:
                    points=[xy(la,lo) for lo,la in poly[0]]
                    c.create_polygon(points,fill=land,outline=grid)
            if tiled and changed:
                c.delete('basemap-labels')
                from map_tiles import draw_labels
                fill=c.cget('background')
                if not (self.anim and layer.draw_scaled(c,center,z,f,fill=fill)):layer.draw(c,center,scale)
                if vector:
                    from vector_render import LOOKS
                    style=LOOKS.get(look,LOOKS['Ciemna'])
                    draw_labels(c,layer.visible_labels(),xy,w,h,(style['city'],style['halo']),tag='basemap-labels')
            if not tiled and changed and not self.moving:
                from offline_details import draw as draw_offline_details
                draw_offline_details(c,xy,w,h,light=light)
            if not tiled:
                for la in range(-80,81,5):
                    x,y=xy(la,lon);c.create_line(0,y,w,y,fill=grid,tags='live');c.create_text(24,y,text=f'{la}°',fill=labels,tags='live')
                for lo in range(-180,181,5):
                    x,y=xy(lat,lo);c.create_line(x,0,x,h,fill=grid,tags='live');c.create_text(x,12,text=f'{lo}°',fill=labels,tags='live')
            self.hit={k:xy(n['lat'],n['lon']) for k,n in located.items() if not only_favorites or k in self.model.favorites}
        else:
            self.background_signature=None;c.delete('all');self.hit={k:(w/2+p[0]*self.zoom+self.pan[0],h/2+p[1]*self.zoom+self.pan[1]) for k,p in self.positions.items() if (not only_favorites or k in self.model.favorites) and (route_nodes is None or k in route_nodes)}
        # Bright colours on a dark basemap, deep saturated ones on a light map.
        dark_base=(tiled and look=='Ciemna') or (not tiled and not light)
        colors=tuple(self.route_colors) if self.route_colors else ROUTE_COLORS_DARK if dark_base else ROUTE_COLORS_LIGHT
        halo='#0b1220' if dark_base else '#ffffff'
        self.update_color_buttons(colors)
        if getattr(self,'legend_palette',None)!=colors:
            self.legend_palette=colors
            for dot,color in zip(self.legend_dots,colors):dot.configure(bg=color)
        self.legend_records=[r for path,r in recent]
        route_labels=('Ostatnia','Poprzednia','2 wcześniej','3 wcześniej')
        for rank,button in enumerate(self.legend_buttons):
            text=route_labels[rank]+' · '+self.route_caption(*recent[rank]) if rank<len(recent) else route_labels[rank]+' · brak trasy'
            if button.cget('text')!=text:button.configure(text=text)
            button.configure(state='normal' if rank<len(recent) else 'disabled',relief='sunken' if rank<len(recent) and recent[rank][1]==self.selected_record else 'flat')
        if geo:self.draw_repeaters(c,xy,w,h,dark_base)
        else:self.repeater_hits=[]
        show_live_routes=only_route_nodes or self.show_live_routes.get()
        routes=[selected_path] if self.selected_record else [path for path,r in recent] if show_live_routes else []
        # Thin paths leave the basemap readable; newest route is drawn last.
        for rank in reversed(range(len(routes))):
            path=routes[rank]
            selected_rank=next((i for i,(path,r) in enumerate(recent) if r==self.selected_record),None)
            color=(colors[selected_rank] if selected_rank is not None else colors[1]) if self.selected_record else colors[rank]
            # Line width from the Opcje slider; older routes one pixel thinner. Thin outline keeps it readable.
            base=int(self.route_width.get())
            width=base if self.selected_record or rank==0 else max(1,base-1)
            segments=[(a,b) for a,b in zip(path,path[1:]) if a in self.hit and b in self.hit]
            # The newest (or picked) route is drawn hop by hop when it appears.
            shown=self.route_progress(self.selected_record if self.selected_record else recent[rank][1],len(segments)) if rank==0 else float(len(segments))
            for index,(a,b) in enumerate(segments):
                x1,y1=self.hit[a];x2,y2=self.hit[b]
                self.edges_hit.append(((a,b),x1,y1,x2,y2))
                self.edge_records.append((rank,self.selected_record if self.selected_record else recent[rank][1]))
                if index>shown:continue
                part=min(1.,shown-index)
                ex,ey=x1+(x2-x1)*part,y1+(y2-y1)*part
                head=part<1 or index==len(segments)-1
                if geo or light:c.create_line(x1,y1,ex,ey,fill=halo,width=width+2,capstyle='round',tags='live')
                c.create_line(x1,y1,ex,ey,fill=color,width=width,arrow='last' if head else 'none',
                              arrowshape=(8+2*width,10+2*width,3+width),capstyle='round',tags=('live','recent-path',f'route-{rank}'))
        displayed=located if geo else self.model.nodes
        selected=displayed.get(self.selected_node) if self.selected_node in self.hit else None
        if selected:
            key=self.selected_node
            info=self.model.registry.get(key,{})
            fields=[LABELS.get(selected['proto'],'Sieć nieznana'),f"ID: {short_id(key)}"]
            if selected['ambiguous']:
                fields.append('Skrót nierozpoznany lub niejednoznaczny')
            elif info:
                fields.append(f'Rola: {role(info)}')
            if position(selected):
                fields.append(f"GPS: {selected['lat']:.6f}, {selected['lon']:.6f}")
                received=info.get('position_received_at')
                if isinstance(received,(int,float)) and math.isfinite(received) and received>0:
                    minutes=int(max(0,time.time()-received)//60)
                    age='mniej niż minuta' if not minutes else f'{minutes} min' if minutes<60 else f'{minutes//60} godz. {minutes%60} min'
                    fields.append(f'Wiek pozycji GPS: {age}')
                else:fields.append('Wiek pozycji GPS: brak danych')
            seen=info.get('last_seen')
            if isinstance(seen,(int,float)) and math.isfinite(seen):
                try:fields.append('Ostatni odbiór: '+time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(seen)))
                except (OSError,OverflowError,ValueError):pass
            activity=[]
            if 'advert_count' in info:activity.append(f"Zapisane ADVERT: {info['advert_count']}")
            if 'packet_count' in info:activity.append(f"Zapisane odbiory od nadawcy: {info['packet_count']}")
            if selected['proto']=='meshcore' and not selected['ambiguous']:
                activity.append(f'Ramki z węzłem w ścieżce (ostatnie do 300): {self.model.relay_receptions(key)}')
            if isinstance(info.get('rssi'),(int,float)) and math.isfinite(info['rssi']):
                activity.append(f"Ostatni zapisany RSSI: {info['rssi']:g} dBm")
            description=selected['label']+'\n'+' · '.join(fields)
            if activity:description+='\n'+' · '.join(activity)
            if self.detail.get()!=description:self.detail.set(description)
            if not self.node_card.winfo_manager():
                self.node_card.pack(fill='x',before=c)
            if not selected['ambiguous'] and not self.node_frames_button.winfo_manager():
                self.node_frames_button.pack(anchor='w',before=c,padx=8,pady=(0,4))
                self.signal_history_button.pack(anchor='w',before=c,padx=8,pady=(0,4))
            elif selected['ambiguous']:
                self.node_frames_button.pack_forget()
                self.signal_history_button.pack_forget()
            if self.on_favorite and key in self.model.registry:
                self.favorite_button.configure(text='Usuń z ulubionych' if key in self.model.favorites else 'Dodaj do ulubionych')
                if not self.favorite_button.winfo_manager():self.favorite_button.pack(anchor='w',before=c,padx=8)
            else:self.favorite_button.pack_forget()
        else:
            self.selected_node=None
            if self.node_card.winfo_manager() and not self.selected_inet:self.node_card.pack_forget()
            if self.node_frames_button.winfo_manager():self.node_frames_button.pack_forget()
            self.signal_history_button.pack_forget()
            self.favorite_button.pack_forget()
        latest=set(routes[0]) if routes and not self.selected_record else set()
        for key,(x,y) in self.hit.items():
            color=sender_color(key,dark=not (light or tiled))
            active=key in latest
            if active and self.selected_record is None:c.create_oval(x-8,y-8,x+8,y+8,outline=colors[0],width=3,tags=('live','recent-node'))
            c.create_oval(x-4,y-4,x+4,y+4,fill=color,outline='#17243b' if light or tiled else '#e3e6f2',width=1,tags='live')
            if key==self.selected_node:
                c.create_oval(x-10,y-10,x+10,y+10,outline='#38bdf8',width=2,tags=('live','selected-node'))
        inet_count=self.draw_inet(c,xy if geo else None,w,h,light or tiled)
        numbers={}
        for number,(key,_,_,_) in enumerate(relay_rows,1):
            numbers.setdefault(key,[]).append(str(number))
        for key,indices in numbers.items():
            if key in self.hit:
                x,y=self.hit[key]
                # Hop number with a contrasting shadow: readable on light, grey and dark maps.
                ink,shadow=('#f3f6ff','#0b1220') if dark_base else ('#17324b','#ffffff')
                for ox,oy in ((1,1),(-1,1),(1,-1),(-1,-1)):
                    c.create_text(x+9+ox,y-8+oy,anchor='sw',text=','.join(indices),fill=shadow,font=('Segoe UI',10,'bold'),tags='live')
                c.create_text(x+9,y-8,anchor='sw',text=','.join(indices),fill=ink,
                              font=('Segoe UI',10,'bold'),tags=('live','relay-number'))
        self.update_card(focus,relay_rows,geo)
        info_text=f"{len(self.model.nodes)} węzłów · {len(self.model.edges)} odcinków · {sum(self.model.visible(r) for r in self.model.records)} ostatnich ramek"+(f" · {len(self.hit)} ze znaną pozycją · "+('OpenStreetMap: internet' if online else 'mapa offline: OpenStreetMap / Protomaps' if vector else 'Natural Earth: miejscowości, drogi, rzeki i granice Europy') if geo else ' · położenie w grafie nie jest geograficzne')
        info_text+=f" · narysowane odcinki: {len(self.edges_hit)}"+((' · HISTORIA' if getattr(self,'history_mode',False) else ' · LIVE') if self.selected_record is None else ' · WYBRANA RAMKA')
        if self.inet_on.get():
            hidden=self.inet_hidden_reason()
            info_text+=f' · APRS-IS ukryte ({hidden})' if hidden else f' · APRS-IS: {inet_count} stacji z {self.inet_age.get()}'+('' if geo else ' (widoczne tylko na mapie)')
        if only_favorites:info_text+=' · tylko ulubione'
        if self.selected_record is None and not show_live_routes:info_text+=' · trasy Live ukryte'
        if self.last_packet:
            info_text+='\nOstatnio: '+self.last_packet
            if self.selected_record is not None:info_text+=' · kliknij Live, aby śledzić nowe trasy'
            elif show_live_routes:info_text+=f' · {self.route_display.get()} i ich węzły' if only_route_nodes else ' · trasy: ostatnia + 3 wcześniejsze'
        if self.info.get()!=info_text:self.info.set(info_text)
        if tiled and geo:
            layer=self.tile_layer()
            c.create_rectangle(0,h-23,w,h,fill=palette()['panel'],outline='',tags='live');c.create_text(10,h-11,anchor='w',text=getattr(layer,'attribution','© OpenStreetMap contributors · openstreetmap.org/copyright'),fill=palette()['muted'],tags='live')
            if online and layer.error:c.create_text(w/2,24,text='Nie udało się pobrać mapy. Sprawdź internet lub wybierz mapę offline.',fill='#805400' if light else '#fbbf24',tags='live')
            elif not layer.images and not self.anim:c.create_text(w/2,24,text='Wczytuję mapę ulic z OpenStreetMap…' if online else 'Rysuję mapę offline…',fill=labels,tags='live')
        elif geo and not online:
            c.create_text(w/2,h-12,text='Uproszczona mapa. Dokładną mapę offline pobierzesz w Opcje → „Mapa offline – pobierz…”.',fill=labels,tags='live')
        if not self.hit and not inet_count:
            empty=('Brak widocznych ulubionych z GPS' if geo else 'Brak widocznych ulubionych') if only_favorites else ('Brak odebranych pozycji węzłów' if geo else 'Czekam na pakiety MeshCore / Meshtastic')
            if only_route_nodes:empty='Brak punktów trasy ze znaną pozycją' if geo and recent else 'Czekam na pakiet ze ścieżką'
            c.create_text(w/2,h/2,text=empty,fill=labels,font=('Segoe UI',14),tags='live')
        if self.selected_record and not self.selected_node:
            missing=[k.removeprefix('hash:')[:8] for k in selected_path if k not in self.hit]
            detail_text=f"Wybrana ramka {self.selected_record.get('capture','?')} · ścieżka: {' → '.join(hops(self.selected_record)[0]) or 'brak wpisów'} · "+(f"Brak pozycji GPS / jednoznacznego ID: {', '.join(missing)}. Linie na mapie wymagają pozycji obu kolejnych repeaterów. Odbierz ich ADVERT z GPS; graf pokazuje pełną ścieżkę bez GPS." if geo and missing else 'Wszystkie wpisy ścieżki są widoczne.' if selected_path else 'Pakiet nie zawiera ścieżki repeaterów.')
            detail_text+='\n'+str(self.selected_record.get('text') or self.selected_record.get('summary') or 'Brak odczytanej treści.')
            if self.detail.get()!=detail_text:self.detail.set(detail_text)
        elif not show_live_routes and not self.selected_node:
            self.detail.set('Trasy Live są ukryte. Nadal możesz wybrać ramkę i wyświetlić jej trasę.')
        elif only_favorites and not self.selected_node:
            self.detail.set('Pokazuję tylko ulubione węzły i odcinki między nimi.')
        elif only_route_nodes and not self.selected_node:
            self.detail.set('Mapa pokazuje punkty tras ze znaną pozycją. Graf pokazuje także wpisy bez GPS.')
        elif geo and not self.selected_node:
            unknown=sorted({k.removeprefix('hash:')[:8] for path in routes for k in path if k not in self.hit})
            detail_text=(f"Brak GPS / jednoznacznego ID dla wpisów tras: {', '.join(unknown[:16])}"+('…' if len(unknown)>16 else '')+'. Punkty z bazy GPS nie muszą należeć do odebranych tras. Odbierz ADVERT tych repeaterów z GPS lub wybierz Graf sieci.' if unknown else 'Linie pokazują ostatnią odebraną trasę i trzy wcześniejsze, niezależnie od czasu. Powtórzone odcinki nakładają się kolorowymi pasami. Punkty bez połączeń: znane pozycje, których nie łączy odebrana ścieżka.')
            if self.detail.get()!=detail_text:self.detail.set(detail_text)
        elif not self.selected_node and self.detail.get()!=GRAPH_DETAIL:
            self.detail.set(GRAPH_DETAIL)
        self.show_inet_card(c)
    # ---------------------------------------------------------- APRS-IS stations (internet, read only)
    def inet_setup(self,parent,toolbar):
        import aprs_is
        self.inet=aprs_is.Feed();self.inet_saved=aprs_is.MapSettings.load()
        self.inet_on=tk.BooleanVar(value=False)
        self.inet_radius=tk.StringVar(value=self.inet_saved.radius);self.inet_age=tk.StringVar(value=self.inet_saved.age)
        self.inet_hit=[];self.selected_inet=None;self.inet_version=-1;self.inet_drawn_at=0.;self.view_center=None
        ttk.Checkbutton(toolbar,text='APRS-IS',variable=self.inet_on,command=self.inet_toggle).pack(side='left',padx=(6,1))
        row=ttk.Frame(parent);row.pack(fill='x',pady=2)
        ttk.Checkbutton(row,text='Stacje APRS z internetu (APRS-IS, tylko odbiór)',variable=self.inet_on,command=self.inet_toggle).pack(side='left')
        ttk.Label(row,text='Promień:').pack(side='left',padx=(10,2))
        radius=ttk.Combobox(row,textvariable=self.inet_radius,values=aprs_is.FEED_RADII,state='readonly',width=7);radius.pack(side='left')
        radius.bind('<<ComboboxSelected>>',lambda event:self.inet_restart())
        ttk.Label(row,text='Pokaż z ostatnich:').pack(side='left',padx=(10,2))
        age=ttk.Combobox(row,textvariable=self.inet_age,values=tuple(aprs_is.FEED_AGES),state='readonly',width=8);age.pack(side='left')
        age.bind('<<ComboboxSelected>>',lambda event:(self.inet_store(),self.draw()))
        ttk.Button(row,text='Środek tutaj',command=self.inet_recenter).pack(side='left',padx=6)
        self.inet_status=tk.StringVar(value='Wyłączone · stacje z sieci APRS-IS (tej samej, z której korzysta aprs.fi) wokół środka mapy')
        ttk.Label(parent,textvariable=self.inet_status,style='MainMuted.TLabel').pack(anchor='w')
        self.inet_link=ttk.Button(self,text='Otwórz stację na aprs.fi',command=self.inet_open)
        if self.inet_saved.enabled:
            self.inet_on.set(True);self.after(300,self.inet_toggle)
    def inet_view(self):return self.view_center or self.geo_center
    def inet_store(self):
        import aprs_is
        self.inet_saved=aprs_is.MapSettings(self.inet_on.get(),self.inet_radius.get(),self.inet_age.get(),
                                            self.inet.center or self.inet_saved.center)
        self.inet_saved.save()
    def inet_toggle(self):
        if self.closed:return
        if self.inet_on.get():self.inet_restart(self.inet_saved.center or self.inet_view())
        else:
            self.inet.stop();self.selected_inet=None;self.inet_store()
            self.inet_status.set('Wyłączone');self.draw()
    def inet_recenter(self):
        self.inet.clear();self.inet_on.set(True);self.inet_restart(self.inet_view())
    def inet_restart(self,center=None):
        if not self.inet_on.get():
            self.inet_store();return
        import aprs_is
        center=center or self.inet.center or self.inet_view()
        self.inet.start(center[0],center[1],int(self.inet_radius.get().split()[0]),call=aprs_is.Settings.load().call)
        self.inet_store();self.redraw_pending=True
    def inet_open(self):
        import webbrowser,aprs_is
        if self.selected_inet:webbrowser.open(aprs_is.aprs_fi_url(self.selected_inet['name']))
    def inet_hidden_reason(self):
        """APRS-IS stations belong to APRS: not over MeshCore / Meshtastic, not over one route."""
        if 'aprs' not in self.model.visible_networks:return 'odbierasz inną sieć niż APRS'
        if self.selected_record is not None or self.route_limit() is not None:return 'widok trasy'
        return ''
    def draw_inet(self,c,xy,w,h,light):
        self.inet_hit=[]
        if xy is None or not self.inet_on.get():return 0
        if self.inet_hidden_reason():
            self.selected_inet=None;return 0
        import aprs_is
        stations=self.inet.snapshot(aprs_is.FEED_AGES.get(self.inet_age.get(),3600))
        self.inet_version=self.inet.version;self.inet_drawn_at=time.monotonic()
        heard={k.split(':',1)[1] for k in self.hit if k.split(':',1)[0] in CALL_NETWORKS}   # already drawn as heard on radio
        fill,edge,ink=('#2563eb','#ffffff','#17324b') if light else ('#7cc4ff','#0f1022','#cfe3ff')
        labels=len(stations)<=250
        if self.selected_inet:
            self.selected_inet=next((s for s in stations if s['name']==self.selected_inet['name']),None)
        for s in sorted(stations,key=lambda s:s['time']):
            if s['name'] in heard:continue
            x,y=xy(s['lat'],s['lon'])
            if not (-20<=x<=w+20 and -20<=y<=h+20):continue
            c.create_polygon(x,y-5,x+5,y,x,y+5,x-5,y,fill=fill,outline=edge,tags=('live','inet'))
            if labels:c.create_text(x+7,y,anchor='w',text=s['name'],fill=ink,font=('Segoe UI',8),tags=('live','inet'))
            if self.selected_inet and s['name']==self.selected_inet['name']:
                c.create_oval(x-10,y-10,x+10,y+10,outline='#38bdf8',width=2,tags=('live','selected-node'))
            self.inet_hit.append((x,y,s))
        return len(self.inet_hit)
    def show_inet_card(self,c):
        s=self.selected_inet
        if not s or self.selected_node or self.selected_record is not None:
            if self.inet_link.winfo_manager():self.inet_link.pack_forget()
            return
        minutes=int(max(0,time.time()-s['time'])//60)
        age='mniej niż minutę' if not minutes else f'{minutes} min' if minutes<60 else f'{minutes//60} godz. {minutes%60} min'
        text=(f"{s['name']} · {s['kind']} z APRS-IS (internet, nie odebrana tym odbiornikiem)\n"
              f"GPS: {s['lat']:.5f}, {s['lon']:.5f} · ostatni raport {age} temu · raportów od włączenia: {s['count']}"
              +(f" · przez: {s['path']}" if s.get('path') else '')+(f"\n{s['comment']}" if s.get('comment') else ''))
        if self.detail.get()!=text:self.detail.set(text)
        if not self.node_card.winfo_manager():self.node_card.pack(fill='x',before=c)
        if not self.inet_link.winfo_manager():self.inet_link.pack(anchor='w',before=c,padx=8,pady=(0,4))
    def tick(self):
        if self.closed:return
        if not self.paused and self.winfo_ismapped():
            if self.mode.get()=='Graf sieci' and self.layout_steps:
                self.layout_steps-=1
                self.layout()
                self.redraw_pending=True
            layer=self.tiles if self.mode.get()=='Mapa ulic — OpenStreetMap' else self.vtiles if self.mode.get()=='Mapa offline — Europa' and self.vector_ready else None
            if layer and not self.anim:
                if layer.update(tk):
                    self.background_signature=None
                    self.redraw_pending=True
                if self.tile_error!=layer.error:self.redraw_pending=True
            if self.inet_on.get():
                since=time.monotonic()-self.inet_drawn_at
                if (self.inet.version!=self.inet_version and since>2) or since>30:self.redraw_pending=True
                status=f'{self.inet.state} · w pamięci: {len(self.inet.stations)} stacji · dane z sieci APRS-IS (jak aprs.fi), nie z radia'
                if self.inet_status.get()!=status:self.inet_status.set(status)
            if self.redraw_pending:self.draw()
        self.after(80,self.tick)
