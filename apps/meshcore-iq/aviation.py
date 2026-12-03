"""Receive-only DF17 ADS-B, airborne global CPR and experimental beacon ID.
Independent implementation; no error correction, surface CPR or MLAT.
"""
import math, time
from collections import deque
import numpy as np
from scipy.signal import resample_poly

def crc24(data):
    r=0
    for byte in data:
        for bit in range(7,-1,-1):
            r=(r<<1)|((byte>>bit)&1)
            if r&0x1000000:r^=0x1fff409
    return r

def nl(lat):
    lat=abs(lat)
    if lat>=87:return 1 if lat>87 else 2
    return int(math.floor(2*math.pi/math.acos(1-(1-math.cos(math.pi/30))/math.cos(math.radians(lat))**2)))

def cpr(even,odd):
    if abs(even['time']-odd['time'])>10:return None
    ye,yo=even['y']/131072,odd['y']/131072
    j=math.floor(59*ye-60*yo+.5)
    le=6*((j%60)+ye);lo=360/59*((j%59)+yo)
    if le>=270:le-=360
    if lo>=270:lo-=360
    if abs(le)>90 or abs(lo)>90 or nl(le)!=nl(lo):return None
    newest=odd if odd['time']>even['time'] else even
    parity=newest['odd'];lat=lo if parity else le
    n=nl(lat);ni=max(n-parity,1)
    xe,xo=even['x']/131072,odd['x']/131072
    m=math.floor(xe*(n-1)-xo*n+.5)
    lon=360/ni*((m%ni)+newest['x']/131072)
    if lon>180:lon-=360
    return lat,lon,newest['time']

def packet(raw,at=None):
    if not isinstance(raw,(str,bytes,bytearray,memoryview,list,tuple)):return None
    if len(raw)!=(28 if isinstance(raw,str) else 14):return None
    try:b=bytes.fromhex(raw) if isinstance(raw,str) else bytes(raw)
    except (TypeError,ValueError,OverflowError):return None
    if len(b)!=14 or b[0]>>3!=17 or crc24(b):return None
    at=time.time() if at is None else at
    m=int.from_bytes(b[4:11],'big')
    def bits(start,length):return (m>>(56-start-length))&((1<<length)-1)
    tc=bits(0,5);r={'icao':b[1:4].hex().upper(),'time':at,'raw_hex':b.hex().upper(),'type_code':tc,'crc_ok':True}
    if 1<=tc<=4:
        chars='#ABCDEFGHIJKLMNOPQRSTUVWXYZ#####_###############0123456789######'
        r['callsign']=''.join(chars[bits(8+i*6,6)] for i in range(8)).replace('_',' ').replace('#','').strip()
    elif 9<=tc<=18 or 20<=tc<=22:
        altitude=bits(8,12)
        if 9<=tc<=18 and altitude&16:
            r['altitude_m']=(((altitude&0xfe0)>>1)|(altitude&15))*25*.3048-1000*.3048
            r['altitude_kind']='barometryczna'
        # GNSS altitude and Gillham Q=0 deliberately left uninterpreted.
        r['cpr']={'odd':bits(21,1),'y':bits(22,17),'x':bits(39,17),'time':at,'kind':'baro' if tc<=18 else 'gnss'}
    elif tc==28 and bits(5,3)==1:
        from aircraft_alerts import identity13,emergency
        r.update(squawk=identity13(bits(11,13)),emergency=emergency(bits(8,3)))
    elif tc==19 and bits(5,3) in (1,2):
        factor=4 if bits(5,3)==2 else 1
        ew,ns=bits(14,10),bits(25,10)
        if ew and ns:
            vx=(ew-1)*factor*(-1 if bits(13,1) else 1)
            vy=(ns-1)*factor*(-1 if bits(24,1) else 1)
            r['speed_kmh']=math.hypot(vx,vy)*1.852
            r['track_deg']=math.degrees(math.atan2(vx,vy))%360
    return r

class Aircraft:
    def __init__(self):self.rows={}
    def feed(self,r):
        if not r:return None
        at=r['time'];key=r['icao']
        # Bound memory to recent aircraft, even before map is opened.
        for k in list(self.rows):
            if at-self.rows[k]['time']>600:del self.rows[k]
        a=self.rows.get(key)
        if a is None:
            a=self.rows[key]={'icao':key,'trail':[],'pairs':{},'history':deque(maxlen=900),'history_metrics':{}}
        previous_position=a.get('position_time',-1)
        a.update({k:v for k,v in r.items() if k not in ('cpr','squawk','emergency')})
        for field in ('altitude_m','speed_kmh'):
            value=r.get(field)
            if isinstance(value,(int,float)) and math.isfinite(value):
                previous=a['history_metrics'].get(field)
                if previous is None or at>=previous[0]:
                    a['history_metrics'][field]=(at,value)
        for field in ('squawk','emergency'):
            if field in r and at>=a.get(field+'_time',-1):a[field]=r[field];a[field+'_time']=at
        a.setdefault('source','Lokalny RTL / nagranie')
        if 'lat' in r and 'position_time' in r:
            point=(r['lat'],r['lon'],r['position_time'])
            if not a['trail'] or point[2]>a['trail'][-1][2]:a['trail'].append(point);a['trail']=a['trail'][-60:]
        if 'cpr' in r:
            p=r['cpr'];pairs=a['pairs'].setdefault(p['kind'],{})
            pairs[p['odd']]=p
            pos=cpr(pairs[0],pairs[1]) if 0 in pairs and 1 in pairs else None
            if pos:
                lat,lon,t=pos
                if t>=a.get('position_time',-1):
                    a.update(lat=lat,lon=lon,position_time=t)
                    a['trail'].append((lat,lon,t));a['trail']=a['trail'][-60:]
        position_time=a.get('position_time',-1)
        history=a['history']
        if 'lat' in a and 'lon' in a and position_time>previous_position and (not history or position_time-history[-1][2]>=2):
            metrics=[]
            for field in ('altitude_m','speed_kmh'):
                measured_at,value=a['history_metrics'].get(field,(0,None))
                metrics.append(value if -5<=position_time-measured_at<=30 else None)
            history.append((a['lat'],a['lon'],position_time,*metrics))
        while history and at-history[0][2]>1800:
            history.popleft()
        return a

class PPM:
    """2 MS/s magnitude, PPM preamble 0/1/3.5/4.5 us. CRC rejects noise.
    Keep an undecoded tail so frames crossing block boundaries occur once.
    """
    def __init__(self):self.tail=np.empty(0);self.samples=0
    def feed(self,z):
        mag=abs(np.asarray(z));a=np.concatenate((self.tail,mag));base=self.samples-len(self.tail)
        self.samples+=len(mag);end=max(0,len(a)-239);out=[]
        if end:
            high=np.minimum.reduce([a[o:o+end] for o in (0,2,7,9)])
            low=np.maximum.reduce([a[o:o+end] for o in (1,3,4,5,6,8,10,11,12,13,14,15)])
            candidates=np.flatnonzero((high>low*1.35)&(high>low+.025))
            occupied=-1
            for i in candidates:
                if i<occupied:continue
                data=a[i+16:i+240].reshape(112,2)
                raw=np.packbits(data[:,0]>data[:,1]).tobytes()
                if packet(raw,0):
                    out.append((raw,(base+int(i))/2000000));occupied=i+240
        self.tail=a[end:]
        return out

MORSE=dict(zip(['.-','-...','-.-.','-..','.','..-.','--.','....','..','.---','-.-','.-..','--','-.','---','.--.','--.-','.-.','...','-','..-','...-','.--','-..-','-.--','--..','-----','.----','..---','...--','....-','.....','-....','--...','---..','----.'],'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'))

def beacon_audio(z,rate,iq=True,offset=0):
    if iq:
        z=z*np.exp(-2j*np.pi*offset*np.arange(len(z))/rate)
        from scipy.signal import butter,sosfilt
        z=sosfilt(butter(5,min(6000,rate*.4),fs=rate,output='sos'),z)
        z=abs(z)
    z=np.real(z);z=z-np.mean(z)
    g=math.gcd(int(rate),8000)
    return resample_poly(z,8000//g,int(rate)//g)

def beacon_id(audio,rate=8000,tone=1020):
    """Experimental Morse timing; returns symbols too, not a station database."""
    n=int(rate*.02);a=np.asarray(audio);count=len(a)//n
    if count<10:return {'id':'','morse':''}
    a=a[:count*n].reshape(count,n)
    window=np.hanning(n)
    oscillator=window*np.exp(-2j*np.pi*tone*np.arange(n)/rate)
    env=abs(a@oscillator)/window.sum()
    power=np.mean(a*a,axis=1)
    tone_fraction=2*env**2/(power+1e-20)
    if env.max()<.001:return {'id':'','morse':''}
    floor=np.percentile(env,20);peak=np.percentile(env,95)
    if peak<floor*2+.001:return {'id':'','morse':''}
    on=(env>max(floor*2.5,floor+.4*(peak-floor))) & (tone_fraction>.15);edges=np.r_[0,np.flatnonzero(np.diff(on))+1,count]
    runs=[(bool(on[s]),(e-s)*.02) for s,e in zip(edges[:-1],edges[1:])]
    lengths=[d for active,d in runs if active and .04<d<1]
    if not lengths:return {'id':'','morse':''}
    unit=float(np.percentile(lengths,25));symbols=[];current=''
    for active,d in runs:
        if active:
            if d<.06:continue
            if d>1.2:current+='?';continue
            current+='-' if d>unit*2 else '.'
        elif current and d>unit*2:
            symbols.append(current);current=''
    if current:symbols.append(current)
    text=''.join(MORSE.get(s,'?') for s in symbols)
    valid=bool(text) and '?' not in text and len(text)<=5
    return {'id':text if valid else '', 'morse':' '.join(symbols)[:200],'tone_hz':tone,'experimental':True,'confidence':'candidate' if valid else 'unrecognized','reason':'Odczyt Morse’a wymaga porównania z identyfikatorem stacji.' if valid else 'Brak czytelnego identyfikatora: szum, zakłócenia lub niedostrojenie.'}
