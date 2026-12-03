"""Bounded concurrent analysis of the same EU868 capture, not tuner scanning."""
from pathlib import Path
import math,json
from concurrent.futures import ThreadPoolExecutor,as_completed
import numpy as np
from scipy.signal import resample_poly,firwin,lfilter
from presets import PRESETS as MC
from meshtastic_mode import PRESETS as MT
CENTER=869525000
RATE=500000
USABLE=200000  # ±200 kHz flat part of the wider RTL channel filter.
MODES=['Pojedynczy preset','MeshCore EU868 — wiele presetów','Meshtastic EU868 — wiele presetów','MeshCore + Meshtastic EU868']

def profiles(mode):
    grouped={}
    def put(proto,name,freq,bw,sf):
        if abs(freq-CENTER)+bw/2>USABLE:raise ValueError('Kanał nie mieści się w paśmie odbioru: '+name)
        key=(freq,bw,sf)
        p=grouped.setdefault(key,dict(frequency=freq,bw=bw,sf=sf,protocols=[],names=[]))
        if proto not in p['protocols']:p['protocols'].append(proto)
        p['names'].append(name)
    if mode in (MODES[1],MODES[3]):
        for p in MC:
            freq=round(float(p['frequency'])*1e6)
            if 869400000<=freq<=869650000:
                put('meshcore',p['title'],freq,round(float(p['bandwidth'])*1000),int(p['spreading_factor']))
    if mode in (MODES[2],MODES[3]):
        seen=set()
        for p in MT:
            bw=round(float(p['bandwidth'])*1000);sf=int(p['spreading_factor'])
            if bw>250000 or (bw,sf) in seen:continue # EU868 region is only 250 kHz.
            seen.add((bw,sf))
            slots=250000//bw
            for slot in range(slots):
                freq=869400000+bw//2+slot*bw
                put('meshtastic',p['title']+f' / slot {slot+1}',freq,bw,sf)
    return list(grouped.values())

def validate(mode,center,rate,offset=0,input_kind='iq',allow_narrow=False):
    if mode==MODES[0]:return
    if input_kind!='iq':raise ValueError('Wiele presetów EU868 wymaga I/Q, nie audio FM.')
    if rate<8000:raise ValueError('Próbkowanie musi wynosić co najmniej 8000 Hz.')
    if allow_narrow:return
    if rate<500000:raise ValueError('Wiele presetów: wymagane co najmniej 500 kS/s I/Q. Malahit 192 kHz nie wystarczy; wybierz RTL-SDR USB.')
    for p in profiles(mode):
        if abs(p['frequency']-center+offset)+p['bw']/2>rate*.4:
            raise ValueError('Pełne pasmo kanału poza bezpiecznym wejściem I/Q: '+p['names'][0])

class WideChannel:
    """USB 1 MS/s, center shifted +125k, lowpass before decimation to 500k."""
    def __init__(self):
        from fast_dsp import Decimator, Mixer8
        self.taps=firwin(193,225000,fs=1000000)
        self.mixer=Mixer8();self.decimator=Decimator(self.taps,2)
    def feed(self,raw):
        from fast_dsp import u8_iq
        return self.feed_iq(u8_iq(raw))
    def feed_iq(self,z):
        return self.decimator.feed(self.mixer.feed(np.asarray(z,dtype=np.complex64)))

def channel(z,rate,p,center,offset,swap=False):
    if swap:z=z.conj()
    delta=p['frequency']-center+offset
    shifted=z*np.exp(-2j*np.pi*delta*np.arange(len(z))/rate)
    target=p['bw']*2;g=math.gcd(rate,target)
    return resample_poly(shifted,target//g,rate//g).astype(np.complex64),target

def preamble_score(z,rate,bw,sf):
    """Conservative candidate gate, never proof of a valid packet.
    Four symbol phases; coherent FFT peaks across three adjacent upchirps.
    Narrow/weak/colliding chirps can still be missed: keep single mode available.
    """
    n=2*(1<<sf);t=np.arange(n)/rate;duration=(1<<sf)/bw
    down=np.exp(-1j*np.pi*bw/duration*t*t)
    best=0.
    for offset in (0,n//4,n//2,3*n//4):
        count=(len(z)-offset)//n
        if count<3:continue
        for start in range(0,count,256):
            size=min(258,count-start)
            if size<3:continue
            data=z[offset+start*n:offset+(start+size)*n].reshape(size,n)
            power=abs(np.fft.fft(data*down,axis=1))**2
            index=power.argmax(axis=1);ratio=power.max(axis=1)/(power.mean(axis=1)+1e-20)
            delta=abs(np.diff(index));delta=np.minimum(delta,n-delta)
            stable=(delta[:-1]<=3)&(delta[1:]<=3)
            scores=np.minimum.reduce([ratio[:-2],ratio[1:-1],ratio[2:]])
            if np.any(stable):best=max(best,float(scores[stable].max()))
    return best

def decode_multi(z,rate,cfg,directory,decode_one,on_records=None):
    validate(cfg['multi_mode'],cfg['frequency'],rate,cfg['offset'],cfg['input_kind'],allow_narrow=cfg.get('allow_narrow_iq',False))
    directory=Path(directory);cache={};candidates=[];report=[]
    for i,p in enumerate(profiles(cfg['multi_mode'])):
        key=(p['frequency'],p['bw'])
        if key not in cache:cache[key]=channel(z,rate,p,cfg['frequency'],cfg['offset'],cfg['swap'])
        samples,fs=cache[key];score=preamble_score(samples,fs,p['bw'],p['sf'])
        report.append(dict(profile=p,score=score))
        if score>=5:candidates.append((score,i,p,samples,fs))
    # Bound CPU to two processes; all detected preset candidates are attempted.
    candidates.sort(key=lambda p:p[0],reverse=True)
    selected=candidates;records=[];logs=[f'EU868: {len(report)} profili, {len(candidates)} kandydatów. Limit 2 procesy równolegle.\n']
    if cfg.get('allow_narrow_iq'):logs.insert(0,'Malahit: próba bez blokady pasma; profile poza rzeczywistym I/Q mogą nie zostać odkodowane.\n')
    def run(candidate):
        score,i,p,samples,fs=candidate;folder=directory/f'profile-{i:02d}';folder.mkdir()
        c=dict(cfg,protocol=','.join(p['protocols']),multi_mode=MODES[0],frequency=p['frequency'],bw=p['bw'],sf=p['sf'],offset=0,swap=False,decode_timeout=15,decode_budget=2)
        rec,log=decode_one(samples,fs,c,folder)
        for r in rec:r.update(scan_profile=p['names'],scan_capture_center_hz=cfg['frequency'])
        return i,rec,log
    with ThreadPoolExecutor(max_workers=2) as executor:
        future_map={executor.submit(run,c):c for c in selected}
        for future in as_completed(future_map):
            c=future_map[future]
            try:
                i,rec,log=future.result();records.extend(rec);logs.append(f'Profil {i}: {len(rec)} ramek.\n')
                logs.extend(line+'\n' for line in log.splitlines() if line.startswith('[NATIVE] {'))
                if on_records and rec:on_records(rec)
            except Exception as e:
                from diagnostics import write_error
                diagnostic_path=write_error('multi_eu868',e,dict(cfg,profile=c[2]))
                logs.append(f'Profil {c[1]}: błąd {e}; raport: {diagnostic_path}\n')
    (directory/'scan-plan.json').write_text(json.dumps(dict(profiles=report,attempted=[c[1] for c in selected]),ensure_ascii=False,indent=2),encoding='utf-8')
    log=''.join(logs);(directory/'decoder.log').write_text(log,encoding='utf-8')
    (directory/'packets.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
    return records,log
