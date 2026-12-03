"""Read dump1090/readsb snapshots; positions stay attributed to their source."""
import json,math,time
from urllib.request import Request
from network_http import urlopen
from urllib.parse import urlparse
from urllib.error import HTTPError
import errno,ipaddress

PROVIDERS={
    'ADSB.lol':('https://api.adsb.lol/v2','Dane: ADSB.lol · ODbL 1.0 · https://www.adsb.lol'),
    'ADSB.fi':('https://opendata.adsb.fi/api/v3','Dane: adsb.fi · https://adsb.fi · tylko użytek osobisty, niekomercyjny'),
}


def local_server_refused(url,exc):
    host=urlparse(url).hostname
    try:local=ipaddress.ip_address(host or '').is_loopback
    except ValueError:local=host=='localhost'
    reason=getattr(exc,'reason',exc)
    return local and (isinstance(reason,ConnectionRefusedError) or getattr(reason,'errno',None) in (errno.ECONNREFUSED,10061) or getattr(reason,'winerror',None)==10061)

def area_url(provider,lat,lon,radius_km):
    lat,lon,radius_km=map(float,(lat,lon,radius_km))
    if not all(number(n) for n in (lat,lon,radius_km)) or not (-90<=lat<=90 and -180<=lon<=180 and 1<=radius_km<=463):
        raise ValueError('Podaj szerokość −90…90°, długość −180…180° i promień 1…463 km.')
    return f'{PROVIDERS[provider][0]}/lat/{lat:.6f}/lon/{lon:.6f}/dist/{radius_km/1.852:.6f}'

def retry_delay(exc,failures=1):
    delay=min(300,5*2**min(max(failures-1,0),6))
    if isinstance(exc,HTTPError):
        if exc.code==429:delay=max(delay,60)
        try:delay=max(delay,float(exc.headers.get('Retry-After','0')))
        except (TypeError,ValueError):pass
    return min(3600,delay)

def number(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)

def normalize(data,at=None,origin='aircraft.json'):
    at=time.time() if at is None else at
    if not isinstance(data,dict):raise ValueError('Oczekiwany obiekt JSON.')
    items=data.get('aircraft',data.get('ac'))
    if not isinstance(items,list):raise ValueError('Oczekiwana lista aircraft lub ac w JSON.')
    result=[]
    for row in items:
        if not isinstance(row,dict):continue
        key=str(row.get('hex','')).upper()
        if len(key)!=6 or any(c not in '0123456789ABCDEF' for c in key):continue
        seen=row.get('seen',0)
        if not number(seen) or seen<0 or seen>600:continue
        r={'icao':key,'time':at-seen,'source':origin,'callsign':str(row.get('flight','')).strip()}
        for source,target in [('r','registration'),('t','aircraft_type'),('desc','description')]:
            value=row.get(source)
            if isinstance(value,str) and value.strip():r[target]=value.strip()[:160]
        from aircraft_alerts import squawk,emergency
        for field,clean in [('squawk',squawk),('emergency',emergency)]:
            value=clean(row.get(field))
            if value is not None:r[field]=value
        lat,lon,age=row.get('lat'),row.get('lon'),row.get('seen_pos')
        if number(lat) and number(lon) and -90<=lat<=90 and -180<=lon<=180 and number(age) and 0<=age<=300:
            r.update(lat=lat,lon=lon,position_time=at-age)
        if number(row.get('alt_baro')):r.update(altitude_m=row['alt_baro']*.3048,altitude_kind='barometryczna')
        if number(row.get('gs')) and row['gs']>=0:r['speed_kmh']=row['gs']*1.852
        if number(row.get('track')):r['track_deg']=row['track']%360
        result.append(r)
    return result

def fetch(url,origin=None):
    p=urlparse(url)
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:raise ValueError('Podaj URL HTTP/HTTPS do aircraft.json, bez danych logowania.')
    with urlopen(Request(url,headers={'User-Agent':'RadioMesh-IQ/46.1','Accept':'application/json'}),timeout=10) as response:
        raw=response.read(4*1024*1024+1)
    if len(raw)>4*1024*1024:raise ValueError('aircraft.json przekracza 4 MB.')
    rows=normalize(json.loads(raw),origin=origin or 'Sieć: '+p.hostname)
    for provider,(base,credit) in PROVIDERS.items():
        if p.hostname==urlparse(base).hostname:
            for row in rows:row['data_attribution']=credit
    return rows

def display_position(a,now,delay=1.):
    """Interpolate measured fixes one second behind; never extrapolate."""
    trail=a.get('trail',[]);target=now-delay
    if not trail:return a.get('lat'),a.get('lon')
    for before,after in zip(trail,trail[1:]):
        if before[2]<=target<=after[2] and 0<after[2]-before[2]<=10:
            f=(target-before[2])/(after[2]-before[2]);dl=(after[1]-before[1]+180)%360-180
            return before[0]+f*(after[0]-before[0]),(before[1]+f*dl+180)%360-180
    point=next((p for p in reversed(trail) if p[2]<=target),trail[0])
    return point[:2]
