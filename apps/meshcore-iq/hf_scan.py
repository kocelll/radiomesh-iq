"""Receive-only HF sweep and spectral detections, independent of decoders."""
import json,math,os,threading,time
from pathlib import Path
import numpy as np
from spectrum_render import averaged_db,FFT_SIZE

RATE=1000000
MIN_RF=500000
MAX_RF=1766000000
# Convenient receive search ranges, not a transmission band plan.
RANGES={'160 m':(1810000,2000000),'80 m':(3500000,3800000),'40 m':(7000000,7200000),
        '30 m':(10100000,10150000),'20 m':(14000000,14350000),'17 m':(18068000,18168000),
        '15 m':(21000000,21450000),'12 m':(24890000,24990000),'10 m':(28000000,29700000),
        'Radio KF 49 m':(5900000,6200000),'Radio KF 31 m':(9400000,9900000),
        'Radio KF 25 m':(11600000,12100000),'Radio KF 19 m':(15100000,15800000),
        'Aircraft VHF AM':(118000000,137000000),
        'Aircraft UHF AM':(225000000,400000000),
        'Radiosondy 400–406 MHz':(400150000,406000000),
        'VHF 2 m':(144000000,146000000),
        'UHF 70 cm':(430000000,440000000),
        'PMR446 NFM':(446000000,446200000)}

def tuner_center(frequency):
    return int(min(MAX_RF-125000,max(MIN_RF,float(frequency))))

def validate(values):
    cfg={k:float(values[k]) for k in ('low','high','step','dwell','threshold','gain','ppm')}
    if not all(math.isfinite(v) for v in cfg.values()):raise ValueError('Podaj skończone liczby.')
    if not MIN_RF<=cfg['low']<cfg['high']<=MAX_RF:raise ValueError('Zakres odbioru: 0,5–1766 MHz, Od < Do.')
    if not 1000<=cfg['step']<=500000:raise ValueError('Krok: 1000–500000 Hz (nakładające się fragmenty).')
    if not .5<=cfg['dwell']<=30:raise ValueError('Czas obserwacji: 0,5–30 s na fragment.')
    silence=float(values.get('resume_silence',0))
    if not 0<=silence<=60:raise ValueError('Powrót po ciszy: 0–60 s.')
    cfg['resume_silence']=silence
    if not 3<=cfg['threshold']<=60:raise ValueError('Próg ponad szum: 3–60 dB.')
    if not 0<=cfg['gain']<=50 or not -200<=cfg['ppm']<=200:raise ValueError('Gain: 0–50 dB; PPM: −200…200.')
    cfg['index']=int(values['index'])
    if cfg['index']<0:raise ValueError('Indeks USB musi być nieujemny.')
    cfg.update(rate=RATE,biastee=values.get('biastee',False) in (True,1,'1','true','True'),hold=bool(values.get('hold',True)))
    return cfg

def centers(cfg):
    # Offset from each search cell avoids losing its center to the tuner DC spur.
    count=math.ceil((cfg['high']-cfg['low'])/cfg['step'])
    if count>10000:raise ValueError('Ponad 10000 fragmentów na obieg; zwiększ krok lub zawęź zakres.')
    return [tuner_center(cfg['low']+i*cfg['step']+cfg['step']/2+125000) for i in range(count)]

def channel_groups(channels):
    """Keep list order and group adjacent entries on one side of tuner DC."""
    from hf_modes import passband
    groups=[]
    members=[]
    for row in channels:
        frequency=row['frequency']
        lower,upper=passband(row['mode'],row['bandwidth'])
        band=(row,max(MIN_RF,frequency+lower),min(MAX_RF,frequency+upper))
        if not members:
            center=tuner_center(frequency+125000)
            lowest,highest=band[1:]
        else:
            low,high=min(lowest,band[1]),max(highest,band[2])
            candidate=tuner_center(max(center,high+5000))
            if high<candidate-3000 and low>candidate-RATE*.4:
                center,lowest,highest=candidate,low,high
            else:
                groups.append((center,members))
                members=[]
                center=tuner_center(frequency+125000)
                lowest,highest=band[1:]
        members.append(band)
    if members:groups.append((center,members))
    return groups

def _spectrum(z,center,threshold,rate):
    data=np.asarray(z);db=np.fft.fftshift(averaged_db(data-data.mean()));freq=center+np.fft.fftshift(np.fft.fftfreq(FFT_SIZE,1/rate))
    usable=(abs(freq-center)<rate*.4)&(abs(freq-center)>3000)
    floor=float(np.median(db[usable]))
    return db,freq,floor,usable&(db>=floor+threshold)

def _band_hits(spectrum,low,high,rate):
    db,freq,floor,above=spectrum
    mask=above&(freq>=low)&(freq<=high)
    indices=np.flatnonzero(mask);groups=np.split(indices,np.flatnonzero(np.diff(indices)>1)+1)
    hits=[]
    for group in groups:
        if not len(group):continue
        peak=int(group[np.argmax(db[group])]);width=rate/FFT_SIZE
        hits.append(dict(low=max(low,float(freq[group[0]]-width/2)),high=min(high,float(freq[group[-1]]+width/2)),
                         frequency=float(freq[peak]),level=float(db[peak]),above_noise=float(db[peak]-floor)))
    return sorted(hits,key=lambda h:h['above_noise'],reverse=True)[:8]

def detect(z,center,low,high,threshold,rate=RATE):
    return _band_hits(_spectrum(z,center,threshold,rate),low,high,rate)

def store_path():
    from platform_paths import user_data
    return Path(os.environ['RADIOMESH_HF_PATH']) if os.environ.get('RADIOMESH_HF_PATH') else user_data()/'hf-detections.json'

class Detections:
    def __init__(self):
        self.rows=[];self.ignored=[];self.error=''
        try:
            data=json.loads(store_path().read_text(encoding='utf-8'))
            if not isinstance(data,list):raise ValueError('Nieprawidłowa lista wykryć')
            for r in data[:1000]:
                if not isinstance(r,dict):continue
                if all(isinstance(r.get(k),(int,float)) and math.isfinite(r[k]) for k in ('low','high','frequency','level','above_noise','first','last','count')) and MIN_RF<=r['low']<=r['frequency']<=r['high']<=MAX_RF:self.rows.append(dict(r))
        except FileNotFoundError:pass
        except (OSError,ValueError) as e:self.error=str(e)
    def feed(self,hit,at=None):
        if any(a-2000<=hit['frequency']<=b+2000 for a,b in self.ignored):return False
        at=time.time() if at is None else at
        match=next((r for r in self.rows if abs(r['frequency']-hit['frequency'])<=2000 and r['low']-2000<=hit['high'] and r['high']+2000>=hit['low']),None)
        if match:
            match.update(last=at,count=match['count']+1)
            if hit['level']>match['level']:match.update(level=hit['level'],frequency=hit['frequency'])
            match.update(low=min(match['low'],hit['low']),high=max(match['high'],hit['high']),above_noise=max(match['above_noise'],hit['above_noise']))
        else:self.rows.append(dict(hit,first=at,last=at,count=1))
        self.rows.sort(key=lambda r:r['last'],reverse=True);self.rows=self.rows[:1000];return True
    def remove(self,rows):
        for r in rows:
            self.ignored.append((r['low'],r['high']))
            if r in self.rows:self.rows.remove(r)
    def save(self):
        if self.error:raise ValueError('Nie nadpisano nieczytelnego pliku wykryć: '+self.error)
        target=store_path();target.parent.mkdir(parents=True,exist_ok=True);temp=target.with_suffix('.tmp')
        temp.write_text(json.dumps(self.rows,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(target)

class LinkedStop:
    def __init__(self,*events):self.events=events
    def is_set(self):return any(e.is_set() for e in self.events)

def sweep(cfg,stop,resume,force_hold,preview,found,status,log,stream=None,observe=None,cycle_start=None,tuning=None,on_activity=None):
    from spectrum_controls import PREVIEW_INPUT_HZ
    preview_samples=RATE/PREVIEW_INPUT_HZ
    if stream is None:
        from aviation_ui import rtl_stream
        stream=rtl_stream
    scan_cfg=dict(cfg,low=cfg.get('scan_low',cfg['low']),high=cfg.get('scan_high',cfg['high']))
    channels=cfg.get('channels')
    silence_samples=round(cfg.get('resume_silence',0)*RATE)
    groups=None
    cursor=0
    manual=cfg.get('target',cfg.get('fixed',0)-125000) if 'fixed' in cfg else None
    while not stop.is_set():
        request=tuning.take() if tuning else None
        if request is not None:manual=request
        if manual is None and groups is None:
            groups=channel_groups(channels) if channels else [(center,[]) for center in centers(scan_cfg)]
        if manual is None and cursor==0 and cycle_start:cycle_start()
        center,bands=groups[cursor] if manual is None else (tuner_center(manual+125000),[])
        channel=bands[0][0] if bands else None
        end=threading.Event();seen=0;last_check=0;last_preview=0;confirmed={};held=manual is not None;reported=False
        focus=manual if manual is not None else min(scan_cfg['high'],max(scan_cfg['low'],center-125000))
        if channel:focus=channel['frequency']
        def report_samples(z,held):
            if on_activity:
                on_activity(bool(len(z) and last_activity is not None and seen-last_activity<=RATE*.6))
            if observe:
                if channel:observe(z,center,held,focus,channel)
                else:observe(z,center,held,focus)
        next_target=None;resumed=False;last_activity=None
        report_samples(np.empty(0,dtype=complex),False)
        scanning=f'Skanowanie {len(bands)} kanałów' if len(bands)>1 else 'Skanowanie'
        status(('Obserwacja' if held else scanning)+f' · {center/1e6:.6f} MHz')
        def block(z):
            nonlocal seen,last_check,last_preview,held,reported,confirmed,focus,manual,next_target,resumed,channel,last_activity
            seen+=len(z)
            if resume.is_set():
                report_samples(np.empty(0,dtype=complex),False)
                resume.clear();force_hold.clear();resumed=True
                if tuning:tuning.clear()
                end.set();return
            target=tuning.take() if tuning else None
            if target is not None:
                if abs(target-center)>=RATE*.4:
                    next_target=target;end.set();return
                manual=focus=target;held=True;reported=False;channel=None;last_activity=None
            if seen<RATE*.3:return # Discard tuner settling samples.
            if force_hold.is_set():held=True;last_activity=None
            if seen-last_preview>=preview_samples:
                last_preview=max(seen-preview_samples*.3,last_preview+preview_samples)
                preview(np.asarray(z[:16384]).copy(),center)
            if seen-last_check>=RATE*.2:
                last_check=seen
                low,high=(max(MIN_RF,manual-50000),min(MAX_RF,manual+50000)) if manual is not None else (scan_cfg['low'],scan_cfg['high'])
                if channel:
                    spectrum=_spectrum(z,center,cfg['threshold'],RATE)
                    detections=[(row,_band_hits(spectrum,lower,upper,RATE)) for row,lower,upper in bands]
                else:detections=[(None,detect(z,center,low,high,cfg['threshold']))]
                current={};published=set()
                for index,(row,hits) in enumerate(detections):
                    for hit in hits:
                        frequency=hit['frequency']
                        bucket=round(frequency/2000)
                        count=max(confirmed.get((index,bucket+i),0) for i in (-1,0,1))+1
                        current[index,bucket]=count
                        if count<2:continue
                        if frequency not in published:
                            published.add(frequency)
                            found(hit)
                        if cfg['hold'] and not held:
                            held=True
                            channel=row
                            focus=row['frequency'] if row else frequency
                            last_activity=seen
                        if last_activity is not None and (row is channel if row else abs(frequency-focus)<=3000):
                            last_activity=seen
                confirmed=current
                if silence_samples and last_activity is not None and seen-last_activity>=silence_samples:
                    status('Cisza na kanale · wznawiam skanowanie')
                    end.set()
                    return
            if held and not reported:
                status(f'Odsłuch · {focus/1e6:.6f} MHz · Wznów skan wraca do przemiatania' if manual is not None else f'Zatrzymany na sygnale · {focus/1e6:.6f} MHz · Dalej wznawia skan');reported=True
            if channel and not held and len(bands)>1:
                elapsed=max(0,seen-RATE*.3)
                index=min(len(bands)-1,int(elapsed*len(bands)/(RATE*cfg['dwell'])))
                channel=bands[index][0]
                focus=channel['frequency']
            report_samples(z,held)
            if not held and seen>=RATE*(cfg['dwell']+.3):end.set()
        stream(dict(cfg,frequency=center),LinkedStop(stop,end),block,log)
        if next_target is not None:manual=next_target;continue
        if manual is not None:
            if not resumed:return
            if tuning is None:return
            manual=None
        if groups:cursor=(cursor+1)%len(groups)
