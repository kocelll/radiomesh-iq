"""Explicit bounded RTL sample capture; metadata never includes keys."""
from pathlib import Path
import json,threading,time
import numpy as np
LOCK=threading.Lock()
def metric(path,kind,**values):
    if not path:return
    row=dict(local_epoch=time.time(),event=kind,**values)
    with LOCK:
        with Path(path).open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n')
class Trace:
    def __init__(self,folder,cfg,output_rate,seconds=30):
        seconds=min(300,max(.001,float(seconds)));self.save_raw=seconds<=30
        self.folder=Path(folder);self.folder.mkdir(parents=True,exist_ok=True)
        self.limit=int(seconds*1000000);self.output_limit=int(seconds*output_rate)
        self.raw_samples=0;self.filtered_samples=0;self.clipped_components=0;self.blocks=0;self.closed=False
        self.raw=(self.folder/'rtl-raw.u8').open('wb') if self.save_raw else None;self.filtered=(self.folder/'rtl-filtered.cf32').open('wb')
        self.info=dict(format_version=1,started_epoch=time.time(),limit_seconds=seconds,raw_rate=1000000,filtered_rate=output_rate,
            raw_saved=self.save_raw,raw_format='interleaved unsigned8 I,Q; normalize (byte-127.5)/128',filtered_format='little-endian complex64 I,Q',
            tuner_center_hz=cfg['frequency']-125000,filtered_center_hz=cfg['frequency'],digital_shift_hz=-125000,
            settings={k:cfg[k] for k in ('frequency','bw','sf','offset','threshold','swap','input_kind','protocol','multi_mode','gain','ppm','rtl_index') if k in cfg})
        self.write_metadata('recording')
    def feed(self,raw,z):
        if self.closed:return
        n=min(len(raw)//2,self.limit-self.raw_samples);m=min(len(z),self.output_limit-self.filtered_samples)
        if n:
            part=raw[:n*2]
            if self.raw:self.raw.write(part)
            a=np.frombuffer(part,dtype='u1')
            self.clipped_components+=int(np.count_nonzero((a<=1)|(a>=254)));self.raw_samples+=n;self.blocks+=1
        if m:self.filtered.write(np.asarray(z[:m],dtype='<c8').tobytes());self.filtered_samples+=m
        if self.raw_samples>=self.limit and self.filtered_samples>=self.output_limit:self.close('limit_reached')
    def write_metadata(self,status):
        data=dict(self.info,status=status,raw_samples=self.raw_samples,filtered_samples=self.filtered_samples,
                  rail_components=self.clipped_components,rail_fraction=self.clipped_components/max(1,self.raw_samples*2),blocks=self.blocks)
        (self.folder/'metadata.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    def close(self,status='stopped'):
        if self.closed:return
        if self.raw:self.raw.close()
        self.filtered.close();self.closed=True;self.write_metadata(status)
