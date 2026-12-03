"""Live decoder monitoring; output failures must not stop RF or decoding."""
import math,time
import numpy as np
from scipy.signal import resample_poly
from hf_audio import Frontend,Sink

class Playback:
    def __init__(self,cfg,settings,report,sink_factory=None):
        self.cfg=cfg;self.settings=settings;self.report=report;self.sink_factory=sink_factory or Sink
        self.sink=None;self.front=None;self.device=None;self.failed=None;self.at=0
        self.iq=cfg['source']!='Audio / Malahit RX'
    def feed(self,z):
        enabled,volume,device=self.settings()
        if not enabled or volume<=0:
            self.close();self.failed=None;return
        if self.failed==(device,):return
        try:
            if self.iq and self.front is None:
                cfg=self.cfg
                self.front=Frontend(cfg['frequency'],cfg['frequency']+cfg['offset'],'CW' if cfg['mode'].startswith('CW') else cfg['mode'],cfg['rate'],cw_pitch=cfg.get('tone',700))
            if self.sink is not None and device!=self.device:self.close()
            if self.sink is None:self.sink=self.sink_factory(device=device);self.device=device
            if self.front is not None:audio=self.front.feed(z)
            else:
                rate=int(self.cfg['rate']);g=math.gcd(rate,48000)
                audio=np.asarray(z,dtype=np.float32) if rate==48000 else resample_poly(np.asarray(z).real,48000//g,rate//g)
            self.sink.feed(audio,volume)
            now=time.monotonic()
            if now-self.at>.5:
                self.at=now;self.report(f"Dźwięk: {getattr(self.sink,'output_name','wybrane wyjście')} · {round(volume*100)}% · poziom {getattr(self.sink,'level',-120):.0f} dBFS")
        except Exception as error:
            self.close();self.failed=(device,);self.report('Błąd odsłuchu: '+str(error)+' · dekoder nadal pracuje')
    def close(self):
        if self.sink is not None:
            try:self.sink.close()
            except Exception:pass
        self.sink=None
