"""Receive-only OGN APRS client. Display only DDB opt-in devices.

Protocol: https://wiki.glidernet.org/wiki:ogn-flavoured-aprs
Database: https://github.com/glidernet/ogn-ddb
"""
import csv,re,socket,time
from urllib.request import Request
from network_http import urlopen

ATTRIBUTION='Dane: Open Glider Network · https://glidernet.org · urządzenia z włączonym śledzeniem w DDB'

def registry(text):
    result={}
    for row in csv.reader((s for s in text.splitlines() if not s.startswith('#')),quotechar="'"):
        if len(row)<7:continue
        kind,key,model,reg,cn,tracked,identified=row[:7]
        if kind in ('F','I','O') and re.fullmatch('[0-9A-Fa-f]{6}',key) and tracked=='Y':
            result[(kind,key.upper())]={'callsign':(cn or reg) if identified=='Y' else '', 'model':model if identified=='Y' else ''}
    return result

def download_registry():
    with urlopen(Request('https://ddb.glidernet.org/download/',headers={'User-Agent':'RadioMesh-IQ/46.1','Accept':'text/csv'}),timeout=15) as response:
        raw=response.read(16*1024*1024+1)
    if len(raw)>16*1024*1024:raise ValueError('Baza OGN przekracza 16 MB.')
    result=registry(raw.decode('utf-8-sig'))
    if not result:raise ValueError('Brak poprawnej bazy zgód OGN; odbiór wstrzymany.')
    return result

POSITION=re.compile(r"^[^>]+>[^:]+:/([0-9]{6})h([0-9]{2})([0-9]{2}\.[0-9]{2})([NS]).([0-9]{3})([0-9]{2}\.[0-9]{2})([EW]).([0-9]{3})/([0-9]{3})/A=(-?[0-9]{6})(.*)$")

def parse(line,devices,at=None):
    at=time.time() if at is None else at
    m=POSITION.match(line)
    if not m:return
    stamp,ld,lm,ns,od,om,ew,track,speed,alt,comment=m.groups()
    ident=re.search(r'\bid([0-9A-Fa-f]{2})([0-9A-Fa-f]{6})\b',comment)
    if not ident:return
    flags=int(ident[1],16);kind={1:'I',2:'F',3:'O'}.get(flags&3);key=ident[2].upper()
    if flags&0xc0 or (kind,key) not in devices:return
    hour,minute,second=int(stamp[:2]),int(stamp[2:4]),int(stamp[4:])
    if hour>23 or minute>59 or second>59 or float(lm)>=60 or float(om)>=60:return
    t=int(at//86400)*86400+hour*3600+minute*60+second
    t=min((t-86400,t,t+86400),key=lambda v:abs(v-at))
    if not -5<=at-t<=300:return
    lat=(int(ld)+float(lm)/60)*(1 if ns=='N' else -1)
    lon=(int(od)+float(om)/60)*(1 if ew=='E' else -1)
    if not (-90<=lat<=90 and -180<=lon<=180):return
    name=devices[(kind,key)]['callsign']
    # Non-ICAO addresses get their own namespace and never merge with ADS-B.
    address=key if kind=='I' else f'OGN-{kind}-{key}'
    return dict(icao=address,callsign=name or 'OGN',lat=lat,lon=lon,time=t,position_time=t,
                track_deg=int(track)%360,speed_kmh=int(speed)*1.852,altitude_m=int(alt)*.3048,
                altitude_kind='GNSS / OGN',source='Sieć: OGN',data_attribution=ATTRIBUTION)

def stream(lat,lon,radius,stop,on_packet,on_status):
    devices=download_registry();seen=set();count=0
    with socket.create_connection(('aprs.glidernet.org',14580),timeout=10) as sock:
        sock.settimeout(1)
        sock.sendall(f'user RMIQVIEW pass -1 vers RadioMeshIQ 46.1 filter r/{lat:.6f}/{lon:.6f}/{radius:.1f}\r\n'.encode('ascii'))
        buffer=b'';last_keep=time.monotonic();last_data=last_keep;last_status=0;registry_at=last_keep
        on_status('Połączono z OGN; oczekiwanie na pozycje urządzeń z opt-in DDB.')
        while not stop.is_set():
            now=time.monotonic()
            if now-registry_at>3600:
                raise TimeoutError('Odświeżenie zgód OGN DDB po godzinie.')
            if now-last_keep>=30:
                sock.sendall(b'# RadioMeshIQ receive-only\r\n');last_keep=now
            if now-last_data>90:raise TimeoutError('Brak danych / keep-alive OGN przez 90 s.')
            try:chunk=sock.recv(8192)
            except socket.timeout:continue
            if not chunk:raise ConnectionError('Serwer OGN zakończył połączenie.')
            last_data=now;buffer+=chunk
            if len(buffer)>65536:raise ValueError('Nieprawidłowy strumień OGN.')
            while b'\n' in buffer:
                raw,buffer=buffer.split(b'\n',1)
                record=parse(raw.decode('ascii',errors='replace').strip(),devices)
                if record:
                    on_packet(record);seen.add(record['icao']);count+=1
            if now-last_status>=10:
                on_status(f'OGN: {len(seen)} urządzeń · {count} pozycji · ostatnie dane {time.strftime("%H:%M:%S")} · lokalne ramki ADS-B: 0')
                last_status=now
