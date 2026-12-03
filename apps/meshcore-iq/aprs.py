"""Receive-only APRS interpretation and Bell 202/HDLC modem.

Original implementation from APRS 1.01 / AX.25 wire formats, no Dire Wolf code.
CRC checks transport integrity, never callsign ownership. Unknown APRS bodies
remain visible verbatim. No transmitter, network connection or IGate.
"""
import math
import re
import wave
import numpy as np
from scipy.signal import fftconvolve, resample_poly, firwin

LORA_PRESETS = [dict(title='LoRa APRS 433.775 MHz (sprawdź lokalną sieć)',
                     frequency='433.775', bandwidth='125', spreading_factor='12', coding_rate='5')]
AFSK_PRESETS = [dict(title='APRS AFSK 1200 — 144.800 MHz (Europa)',
                     frequency='144.800', bandwidth='125', spreading_factor='12', coding_rate='5')]

APRS_PROTOS = ('lora_aprs', 'aprs_afsk', 'meshcom')  # records read as APRS (MeshCom carries APRS text)

class AudioWindows:
    """Bounded overlapping windows: frame crossing a boundary survives.

    Windows 6 s / stride 3 s cover standard AX.25 UI frames at 1200 baud.
    Duplicate timing hypotheses are removed downstream using absolute time.
    """
    def __init__(self,rate):
        self.rate=rate;self.buffer=np.empty(0);self.start=0
    def feed(self,z):
        self.buffer=np.concatenate((self.buffer,z));out=[]
        while len(self.buffer)>=self.rate*6:
            out.append((self.buffer[:self.rate*6].copy(),self.start/self.rate))
            self.buffer=self.buffer[self.rate*3:];self.start+=self.rate*3
        return out
    def finish(self):
        if len(self.buffer):
            result=(self.buffer,self.start/self.rate);self.buffer=np.empty(0);return [result]
        return []

def crc16(data):
    crc = 0xffff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    return crc ^ 0xffff

def parse_tnc2(line, proto='lora_aprs'):
    match = re.fullmatch(r'([A-Z0-9]{1,6}(?:-\d{1,2})?)>([^:]+):(.*)', line, re.S)
    if not match:
        return None
    source, header, body = match.groups()
    dest, *path = header.split(',')
    if not dest or not body:
        return None
    return enrich(dict(proto=proto, **{'from': source, 'to': dest}, path=','.join(path),
                       text=body, raw_hex=line.encode('ascii', errors='replace').hex(),
                       confidence='struktura APRS — bez uwierzytelnienia', decrypted=True))

def position(body):
    """Unambiguous uncompressed or base-91 compressed coordinates only."""
    m = re.match(r'(\d{2})(\d{2}\.\d{2})([NS])(.)(\d{3})(\d{2}\.\d{2})([EW])(.)', body)
    if m:
        latd, latm, ns, table, lond, lonm, ew, symbol = m.groups()
        lat, lon = int(latd)+float(latm)/60, int(lond)+float(lonm)/60
        if float(latm)>=60 or float(lonm)>=60 or lat>90 or lon>180:
            return None
        return dict(latitude=lat*(-1 if ns=='S' else 1), longitude=lon*(-1 if ew=='W' else 1),
                    symbol_table=table, symbol=symbol, encoding='uncompressed'), body[19:]
    if len(body)>=13 and body[0] in '/\\0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ' and all(33<=ord(c)<=123 for c in body[1:9]):
        def base91(s):
            value=0
            for char in s:value=value*91+ord(char)-33
            return value
        lat=90-base91(body[1:5])/380926
        lon=-180+base91(body[5:9])/190463
        if -90<=lat<=90 and -180<=lon<=180:
            return dict(latitude=lat,longitude=lon,symbol_table=body[0],symbol=body[9],encoding='compressed'),body[13:]
    return None

def enrich(record):
    if record.get('proto') not in APRS_PROTOS:return record
    if record.get('proto')=='meshcom' and record.get('meshcom_kind')!='LoRa APRS':return record  # native MeshCom frame: already read
    r=record.copy();body=r.get('text','');kind=body[:1]
    r['confidence']='CRC AX.25 poprawne — bez uwierzytelnienia' if r.get('ax25_crc_ok') else 'struktura APRS — bez uwierzytelnienia'
    r['aprs_type']=kind;r['mc_channel']='APRS';r['mc_type']='APRS'
    r['interpretation_status']='Nieobsługiwany format; zachowano surową treść.'
    payload=None
    if kind in ('!','='):payload=body[1:]
    elif kind in ('/','@') and len(body)>=8:
        r['timestamp_raw']=body[1:8];payload=body[8:]
    elif kind==';' and len(body)>=18:
        r['object_name']=body[1:10].rstrip();r['object_alive']=body[10]=='*'
        r['timestamp_raw']=body[11:18];payload=body[18:]
    elif kind==')':
        m=re.match(r'\)(.{3,9}?)([!_])(.*)',body,re.S)
        if m:r['item_name']=m[1];r['item_alive']=m[2]=='!';payload=m[3]
    if payload is not None:
        parsed=position(payload)
        if parsed:
            r['position'],r['comment']=parsed;r['mc_type']='APRS_POSITION'
            r['interpretation_status']='Pozycja odczytana; nadawca bez uwierzytelnienia.'
            extra=re.search(r'/A=(\d{6})',r['comment'])
            if extra:r['position']['altitude_m']=round(int(extra[1])*.3048,2)
            motion=re.match(r'(\d{3})/(\d{3})',r['comment'])
            if motion and 1<=int(motion[1])<=360:
                r['position'].update(course_deg=int(motion[1]),speed_kmh=round(int(motion[2])*1.852,2))
    if kind==':' and len(body)>=11 and body[10]==':':
        r['message_to']=body[1:10].strip();r['message_text']=body[11:];r['mc_type']='APRS_MESSAGE'
        r['interpretation_status']='Wiadomość APRS.'
        message=r['message_text']
        if '{' in message:r['message_text'],r['message_id']=message.rsplit('{',1)
        if message.startswith(('ack','rej')):r['acknowledgement']=message[:3];r['message_id']=message[3:]
        for prefix in ('PARM.','UNIT.','EQNS.','BITS.'):
            if message.startswith(prefix):
                r['telemetry_definition']={'kind':prefix[:-1],'values':message[len(prefix):].split(',')}
                r['mc_type']='APRS_TELEMETRY_METADATA'
    if body.startswith('T#'):
        fields=body[2:].split(',')
        if len(fields)>=7 and fields[0].isdigit() and all(re.fullmatch(r'\d{1,3}',v) for v in fields[1:6]) and re.fullmatch(r'[01]{8}',fields[6][:8]):
            r['telemetry']={'sequence':int(fields[0]),'analog_raw':[int(v) for v in fields[1:6]],'digital_bits':fields[6][:8], 'units':'raw; brak zastosowanych definicji EQNS/UNIT'}
            r['mc_type']='APRS_TELEMETRY';r['interpretation_status']='Surowa telemetria T#; bez przypisywania jednostek.'
    if kind=='>':r['status_text']=body[1:];r['mc_type']='APRS_STATUS';r['interpretation_status']='Status APRS.'
    r['summary']=f"{r.get('from','?')} → {r.get('message_to',r.get('to','?'))}: {body}"
    if 'position' in r:
        p=r['position'];r['summary']+=f" | {p['latitude']:.6f}, {p['longitude']:.6f}"
    if 'telemetry' in r:r['summary']+=' | '+str(r['telemetry'])
    return r

def ax25(frame):
    if len(frame)<18 or crc16(frame[:-2])!=int.from_bytes(frame[-2:],'little'):return None
    addresses=[];pos=0
    while pos+7<=len(frame)-4 and len(addresses)<10:
        a=frame[pos:pos+7];pos+=7
        if any(b&1 for b in a[:6]):return None
        call=''.join(chr(b>>1) for b in a[:6]).rstrip()
        if not re.fullmatch('[A-Z0-9]{1,6}',call):return None
        ssid=(a[6]>>1)&15
        addresses.append(call+(f'-{ssid}' if ssid else '')+('*' if len(addresses)>=2 and a[6]&128 else ''))
        if a[6]&1:break
    else:return None
    if len(addresses)<2 or frame[pos:pos+2]!=b'\x03\xf0':return None
    body=frame[pos+2:-2].decode('ascii',errors='replace')
    r=dict(proto='aprs_afsk',**{'from':addresses[1],'to':addresses[0]},path=','.join(addresses[2:]),
           text=body,raw_hex=frame.hex(),ax25_crc_ok=True,decrypted=True)
    return enrich(r)

def hdlc(bits):
    flag=[0,1,1,1,1,1,1,0];start=None;frames=[]
    # Search before removing stuffed zeros: flags are never stuffed.
    hits=np.flatnonzero(np.convolve(np.asarray(bits,dtype=int)*2-1,np.array(flag[::-1])*2-1,'valid')==8)
    for end in hits:
        if start is not None and end>start:
            raw=bits[start:end];data=[];ones=0;valid=True
            for bit in raw:
                if ones==5:
                    if bit:valid=False;break
                    ones=0;continue
                data.append(int(bit));ones=ones+1 if bit else 0
            if valid and len(data)%8==0 and 144<=len(data)<=4096:
                frame=bytes(sum(data[i+j]<<j for j in range(8)) for i in range(0,len(data),8))
                r=ax25(frame)
                if r:frames.append((int(start),r))
        start=int(end)+8
    return frames

def decode_afsk(audio,rate):
    """Noncoherent tone detector, all symbol phases, CRC-selected frames.

    Nominal 1200 baud with transition-based timing recovery. No promise of
    Dire Wolf sensitivity on weak/distorted RF.
    """
    if rate<8000:raise ValueError('AFSK wymaga próbkowania co najmniej 8000 Hz.')
    g=math.gcd(int(rate),48000);x=resample_poly(np.asarray(audio,dtype=float),48000//g,int(rate)//g)
    x=x-np.mean(x) if len(x) else x
    if len(x)<80:return []
    n=np.arange(40)
    energy=[abs(fftconvolve(x,np.exp(2j*np.pi*f*n/48000),mode='valid'))**2 for f in (1200,2200)]
    discriminator=energy[0]-energy[1];found=[]
    decisions=discriminator>0
    edges=np.flatnonzero(decisions[1:]!=decisions[:-1])+1
    def collect(tones,times):
        bits=(tones[1:]==tones[:-1]).astype(np.uint8)
        for symbol,r in hdlc(bits):
            sample=int(times[symbol+1])
            if any(old['raw_hex']==r['raw_hex'] and abs(at-sample)<240 for at,old in found):continue
            r['audio_offset_s']=sample/48000;found.append((sample,r))
    for phase in range(40):
        collect(decisions[phase::40],np.arange(phase,len(discriminator),40))
    # Track tone transitions; NRZI zeros provide clock edges. CRC selects the
    # useful timing phase. Fixed-phase pass above remains useful in noisy bursts.
    for phase in range(0,40,4):
        times=[];tones=[];sample=float(phase);previous=None
        while round(sample)<len(decisions):
            index=round(sample);tone=decisions[index];correction=0.
            if previous is not None and tone!=previous:
                e=np.searchsorted(edges,index)-1
                if e>=0:
                    error=float(edges[e])-(sample-20)
                    if abs(error)<16:correction=.65*error
            times.append(index);tones.append(tone);previous=tone;sample+=40+correction
        collect(np.asarray(tones),np.asarray(times))
    return [r for _,r in sorted(found,key=lambda item:item[0])]

def fm_audio(iq,rate,offset=0,swap=False):
    z=np.asarray(iq,dtype=complex)
    if swap:z=z.conj()
    if offset:z=z*np.exp(-2j*np.pi*offset*np.arange(len(z))/rate)
    # Channel filter before discriminator; reject adjacent FM signals.
    taps=firwin(129,10000,fs=rate)
    z=fftconvolve(z,taps,mode='same')
    return np.angle(z[1:]*z[:-1].conj())

def read_audio_wav(path,channel=0):
    with wave.open(str(path),'rb') as w:
        if w.getsampwidth()!=2 or w.getcomptype()!='NONE' or w.getnchannels() not in (1,2):
            raise ValueError('AFSK: wymagany WAV PCM16 mono lub stereo, audio po FM.')
        rate=w.getframerate();channels=w.getnchannels()
        samples=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').reshape(-1,channels)
        if not 0<=channel<channels:raise ValueError('Wybrany kanał audio nie istnieje w WAV.')
        return samples[:,channel].astype(np.float32)/32768,rate
