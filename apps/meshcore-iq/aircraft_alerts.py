"""Presentation of reported ADS-B emergency/priority and special squawks.
Field semantics: FlightAware dump1090 mode_s.c; no inferred flight situation.
"""
import time
STATES=('none','general','lifeguard','minfuel','nordo','unlawful','downed','reserved')
LABELS={'general':'Alarm ogólny','lifeguard':'Pomoc medyczna','minfuel':'Minimum paliwa',
        'nordo':'Brak łączności','unlawful':'Bezprawna ingerencja','downed':'Statek powietrzny w niebezpieczeństwie'}
SPECIAL={'7500':'7500 · bezprawna ingerencja','7600':'7600 · brak łączności','7700':'7700 · alarm ogólny'}
MAX_AGE=120

def squawk(value):
    if not isinstance(value,str):return None
    value=value.strip()
    return value if len(value)==4 and all(c in '01234567' for c in value) else None

def emergency(value):
    if isinstance(value,int) and not isinstance(value,bool):return STATES[value] if 0<=value<8 else None
    if isinstance(value,str) and value.strip().lower() in STATES:return value.strip().lower()
    return None

def identity13(value):
    digits=[]
    for positions in ((11,9,7),(5,3,1),(12,10,8),(4,2,0)):
        digits.append(str(sum(((value>>p)&1)<<i for i,p in enumerate(positions))))
    return ''.join(digits)

def status(a,now=None):
    now=time.time() if now is None else now;items=[];fresh=[]
    for field,mapping in (('emergency',LABELS),('squawk',SPECIAL)):
        label=mapping.get(a.get(field))
        if label:
            age=max(0,now-a.get(field+'_time',a.get('time',0)))
            items.append(label);fresh.append(age<=MAX_AGE)
    if not items:return '',False,False
    stale=not any(fresh)
    shown=items if stale else [label for label,current in zip(items,fresh) if current]
    return ('Ostatnio: ' if stale else 'ZGŁOSZENIE: ')+' · '.join(dict.fromkeys(shown)),not stale,stale
