"""Fixed-center stereo I/Q monitoring; never commands a radio frequency."""
import queue,time
import numpy as np
from hf_scan import detect
from spectrum_controls import PREVIEW_MAX_HZ

SOURCE='Malahit / I/Q – ręczne strojenie'

def inputs():
    import sounddevice as sd
    hosts=sd.query_hostapis()
    return [(i,f"{i}: {d['name']} [{hosts[d['hostapi']]['name']}]") for i,d in enumerate(sd.query_devices()) if d['max_input_channels']>=2]

def capture(cfg,stop,block,log):
    import sounddevice as sd
    chunks=queue.Queue(12);failure=[]
    def callback(a,n,t,flags):
        if flags:
            failure.append('Przerwa wejścia I/Q: '+str(flags));stop.set();return
        try:chunks.put_nowait(a.copy())
        except queue.Full:failure.append('Pełny bufor wejścia I/Q; odbiór zatrzymany.');stop.set()
    options={}
    device=sd.query_devices(cfg['device'])
    if 'WASAPI' in sd.query_hostapis(device['hostapi'])['name']:
        options['extra_settings']=sd.WasapiSettings(exclusive=True)
    log(f"Malahit I/Q: {device['name']} · {cfg['rate']} Hz · stereo. Częstotliwość ustaw ręcznie na radiu.\n")
    with sd.InputStream(device=cfg['device'],samplerate=cfg['rate'],channels=2,dtype='float32',blocksize=max(256,cfg['rate']//PREVIEW_MAX_HZ),callback=callback,**options):
        while not stop.is_set():
            try:a=chunks.get(timeout=.2)
            except queue.Empty:continue
            z=a[:,0]+1j*a[:,1]
            block(z.conj() if cfg.get('swap') else z)
    if failure:raise RuntimeError(failure[0])

def monitor(cfg,stop,preview,found,audio,stream=capture):
    center=cfg['center'];rate=cfg['rate'];seen=0;last=0;last_preview=0;confirmed={};pending=[]
    recent=np.empty(0,dtype=np.complex64)
    def block(z):
        nonlocal seen,last,last_preview,confirmed,pending,recent
        audio.feed(z,center,True,center)
        seen+=len(z);pending.append(z)
        recent=np.concatenate((recent,z))[-16384:]
        if seen-last_preview>=rate//PREVIEW_MAX_HZ:
            last_preview=seen
            preview(recent.copy(),center,rate)
        if seen-last<rate*.2:return
        last=seen;a=np.concatenate(pending);pending=[]
        current={}
        for hit in detect(a,center,center-rate*.4,center+rate*.4,cfg['threshold'],rate=rate):
            bucket=round(hit['frequency']/2000)
            count=max(confirmed.get(bucket+i,0) for i in (-1,0,1))+1;current[bucket]=count
            if count>=2:found(hit)
        confirmed=current
    stream(cfg,stop,block,cfg.get('log',lambda s:None))
