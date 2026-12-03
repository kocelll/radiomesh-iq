"""Persistent identity helpers. MeshCore prefixes never resolve Meshtastic IDs."""
import math,re

NETWORKS=('meshcore','meshtastic','meshcom','aprs')
LABELS={'meshcore':'MeshCore','meshtastic':'Meshtastic','meshcom':'MeshCom','aprs':'APRS'}
CALL_NETWORKS=('meshcom','aprs')  # stations named by callsign, keyed 'meshcom:SP5ABC-1'
CALL_RE=r'[A-Z0-9]{1,9}(?:-[A-Z0-9]{1,2})?'
MT_ROLES={0:'CLIENT',1:'CLIENT_MUTE',2:'ROUTER',3:'ROUTER_CLIENT',4:'REPEATER',5:'TRACKER',6:'SENSOR',7:'TAK',8:'CLIENT_HIDDEN',9:'LOST_AND_FOUND',10:'TAK_TRACKER',11:'ROUTER_LATE',12:'CLIENT_BASE'}

def mt_role(value):
    if value=='ATAK':return 'TAK'
    match=re.fullmatch(r'UNKNOWN\((\d+)\)',str(value))
    if match:return MT_ROLES.get(int(match[1]),str(value))
    if isinstance(value,int):return MT_ROLES.get(value,f'UNKNOWN({value})')
    return value or 'CLIENT'

def network(info):
    proto=info.get('proto','meshcore')
    return 'aprs' if proto in ('lora_aprs','aprs_afsk') else proto

def call_key(net,call):
    key=f'{net}:{str(call or "").strip().upper().rstrip("*")}'
    return key if valid_key(key) else None

def short_id(key):
    for prefix in ('sender:','hash:','meshcom:','aprs:'):key=key.removeprefix(prefix)
    return key

def mt_key(value):
    text=str(value or '').lower()
    if re.fullmatch(r'![0-9a-f]{8}',text) and text not in ('!00000000','!ffffffff'):
        return 'sender:'+text
    return None

def valid_key(key):
    if re.fullmatch(r'(meshcom|aprs):'+CALL_RE,key):return bool(re.search('[A-Z]',key.split(':',1)[1]) and re.search('[0-9]',key.split(':',1)[1]))
    return bool(re.fullmatch(r'[0-9A-F]{64}',key) or (key.startswith('sender:') and mt_key(key[7:])==key))

def position(info):
    lat,lon=info.get('lat'),info.get('lon')
    return (all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (lat,lon))
            and -85<=lat<=85 and -180<=lon<=180 and (lat!=0 or lon!=0))

def name(info,key):return info.get('mc_name') or info.get('node_long') or info.get('node_short') or info.get('callsign') or key.removeprefix('sender:')[:8]

def role(info):
    if network(info)=='meshtastic':return info.get('role') or 'Nieznana (brak NodeInfo)'
    if network(info)=='meshcom':return info.get('hardware') or 'Stacja MeshCom'
    if network(info)=='aprs':return 'Stacja APRS'
    value=info.get('mc_role')
    return {'ChatNode':'Companion','RoomServer':'Serwer pokoju','Sensor':'Czujnik'}.get(value,value or 'Nieznany')

def selected(protocol,mode):
    if mode=='MeshCore + Meshtastic EU868':return {'meshcore','meshtastic'}
    if mode=='MeshCore EU868 — wiele presetów':return {'meshcore'}
    if mode=='Meshtastic EU868 — wiele presetów':return {'meshtastic'}
    return {{'lora_aprs':'aprs','aprs_afsk':'aprs'}.get(protocol,protocol)} & set(NETWORKS)

class Visibility:
    """One shared selection for table and map; hiding never deletes registry."""
    def __init__(self,protocol,mode,on_change):
        import tkinter as tk
        self.protocol=protocol;self.mode=mode;self.on_change=on_change;self.bars=[]
        self.flags={p:tk.BooleanVar(value=True) for p in NETWORKS}
        self.last_scope=None
        for var in (protocol,mode,*self.flags.values()):var.trace_add('write',self.update)
    def toolbar(self,parent):
        from tkinter import ttk
        bar=ttk.Frame(parent)
        for p in ('meshcore','meshtastic'):ttk.Checkbutton(bar,text='Pokaż '+LABELS[p],variable=self.flags[p]).pack(side='left',padx=3)
        self.bars.append(bar);return bar
    def update(self,*_):
        scope=selected(self.protocol.get(),self.mode.get())
        mixed=len(scope)>=2
        for bar in self.bars:
            if mixed:bar.pack(side='left',padx=4)
            else:bar.pack_forget()
        # Single-network mode must show that network even if hidden in mixed mode.
        self.last_scope=scope
        self.on_change({p for p in scope if not mixed or self.flags[p].get()})
