"""Match public scope names against the per-packet MeshCore transport HMAC."""
import hashlib, hmac, json, sys
from functools import lru_cache
from pathlib import Path
from platform_paths import user_data

REQUIRED_NAMES = ('#waw', '#pl') + tuple('#pl-'+c for c in ('ds','kp','ld','lb','lu','ma','mz','op','pk','pd','pm','sk','sl','wn','wp','zp'))
DEFAULT_NAMES = REQUIRED_NAMES + ('#mazowsze', '#warszawa', '#pl', '#polska', '#local', '#region')
NAMES_PATH = user_data() / 'region-names.json'

def configured_names():
    try:
        data=json.loads(NAMES_PATH.read_text(encoding='utf-8'))
        if isinstance(data,list):return tuple(dict.fromkeys(REQUIRED_NAMES+tuple(str(n).strip() for n in data if str(n).strip())))
    except (OSError,ValueError):pass
    return DEFAULT_NAMES

@lru_cache(maxsize=1)
def catalog_names():
    from platform_paths import resource
    try:
        data=json.loads(resource('region-catalog.json').read_text(encoding='utf-8'))
        return tuple('#'+n for n in data['codes'] if isinstance(n,str) and n and not n.startswith('$'))
    except (OSError,ValueError,KeyError,TypeError):return ()

def names():
    return tuple(dict.fromkeys(configured_names()+catalog_names()))

def save_names(values):
    NAMES_PATH.parent.mkdir(parents=True,exist_ok=True)
    NAMES_PATH.write_text(json.dumps(list(dict.fromkeys(values)),ensure_ascii=False,indent=2),encoding='utf-8')

@lru_cache(maxsize=8192)
def region_key(name):
    name=name if name.startswith('#') else '#'+name
    return hashlib.sha256(name.encode('utf-8')).digest()[:16]

def transport_code(name, payload_type, payload):
    key=region_key(name)
    code=int.from_bytes(hmac.new(key,bytes([payload_type])+payload,hashlib.sha256).digest()[:2],'little')
    return 1 if code==0 else 65534 if code==65535 else code

@lru_cache(maxsize=256)
def match_names(candidates,payload_type,payload,code):
    return tuple(dict.fromkeys(n if n.startswith('#') else '#'+n for n in candidates
        if not n.startswith('$') and transport_code(n,payload_type,payload)==code))

def enrich(record):
    if record.get('proto')!='meshcore':return record
    for field in ('mc_has_region','mc_region_code','mc_transport_code_2','mc_region_transport_hex','mc_region_names','mc_region_name'):
        record.pop(field,None)
    record['mc_region_status']='nieustalony'
    try:raw=bytes.fromhex(record.get('raw_hex',''))
    except (ValueError,TypeError):return record
    if len(raw)<3:return record
    route=raw[0]&3;offset=5 if route in (0,3) else 1
    if len(raw)<=offset:return record
    path=raw[offset];size=(path>>6)+1;length=(path&63)*size
    if size==4 or length>64 or len(raw)<=offset+1+length:return record
    record['mc_has_region']=route in (0,3)
    record['mc_region_status']='z regionem' if record['mc_has_region'] else 'bez regionu'
    if record['mc_has_region']:
        record['mc_region_code']=int.from_bytes(raw[1:3],'little')
        record['mc_transport_code_2']=int.from_bytes(raw[3:5],'little')
        record['mc_region_transport_hex']=raw[1:5].hex()
        candidates=list(names())
        channel=record.get('mc_channel','')
        if channel.startswith('#'):candidates.append(channel)
        matches=list(match_names(tuple(candidates),(raw[0]>>2)&15,raw[offset+1+length:],record['mc_region_code']))
        record['mc_region_names']=matches
        if len(matches)==1:record['mc_region_name']=matches[0]
    return record

def label(record):
    if record.get('proto')!='meshcore':return '—'
    enrich(record)
    status=record['mc_region_status']
    if record.get('mc_has_region'):
        matches=record.get('mc_region_names',[])
        name=matches[0].removeprefix('#') if len(matches)==1 else ('niejednoznaczny: '+', '.join(n.removeprefix('#') for n in matches) if matches else 'region nierozpoznany')
        return f"{name} · 0x{record['mc_region_code']:04X}"
    return status

def message_label(receptions):
    from collections import Counter
    counts=Counter(label(r) for r in receptions if r.get('proto')=='meshcore')
    return '; '.join(f'{name} ({count}×)' for name,count in counts.items())
