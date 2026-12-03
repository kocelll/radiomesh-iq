"""Stateful receive-only AM/SSB/CW/FM audio, optional bounded output sink."""
import queue,time
import numpy as np
from scipy.signal import firwin,lfilter

class Frontend:
    rate=1000000
    def __init__(self,center,dial,mode,rate=1000000,cw_pitch=700,bandwidth=None):
        if rate not in (48000,96000,192000,240000,960000,1000000):raise ValueError('Odsłuch I/Q: 48, 96, 192, 240 lub 1000 kS/s.')
        self.rate=rate
        self.mode=mode;self.phase=0;self.omega=2*np.pi*(dial-center-(cw_pitch if mode=='CW' else 0))/self.rate
        self.stages=[];fs=self.rate
        if mode=='WFM':
            if rate<192000:raise ValueError('Radio UKF FM wymaga co najmniej 192 kS/s I/Q.')
            factors={1000000:(5,),960000:(5,)}.get(rate,())
        else:
            factors=(5,5) if rate==1000000 else (() if rate==48000 else (rate//48000,))
        for factor in factors:
            taps=firwin(129,(.45 if mode=='WFM' else .4)*fs/factor,fs=fs);self.stages.append([taps,np.zeros(128,dtype=complex),factor,0]);fs//=factor
        from hf_modes import passband
        low,high=passband(mode,bandwidth)
        if mode=='CW':low,high=max(50,cw_pitch+low),cw_pitch+high
        n=np.arange(257)-128
        self.taps=firwin(257,(high-low)/2,fs=fs)*np.exp(2j*np.pi*(high+low)/2*n/fs);self.zi=np.zeros(256,dtype=complex)
        self.direct_audio=fs==48000
        self.demod_rate=fs
        self.dc=np.zeros(1);self.previous=1+0j
        self.measure_level=False
        self.level_dbfs=-120.
        from math import gcd
        divisor=gcd(fs,48000)
        self.up=48000//divisor;self.down=fs//divisor
        count=385 if mode=='WFM' and self.up>1 else 129
        self.resample=firwin(count,15000 if mode=='WFM' else 18000,fs=fs*self.up)*self.up
        self.resample_state=np.zeros(count-1);self.resample_phase=0
        self.deemphasis=np.exp(-1/(fs*50e-6));self.deemphasis_state=np.zeros(1)
        # r29: NB on the decimated baseband, NR/ANF on the 48 kHz audio (audio_dsp).
        from audio_dsp import NoiseBlanker,SpectralCleaner
        self.blanker=NoiseBlanker(fs);self.blank=False
        self.cleaner=SpectralCleaner(48000)
    def configure_dsp(self,dsp):
        """dsp: {'nb':bool,'nr':bool,'anf':bool,'nr_level':0..1}. NB not for WFM, ANF only for AM/SSB voice."""
        dsp=dsp or {}
        self.blank=bool(dsp.get('nb')) and self.mode!='WFM'
        self.cleaner.configure(bool(dsp.get('nr')) and self.mode!='WFM',
                               bool(dsp.get('anf')) and self.mode in ('AM','USB','LSB'),
                               dsp.get('nr_level'))
    def feed(self,samples,multiplex=None):
        z=np.asarray(samples,dtype=complex).reshape(-1)
        z=z*np.exp(-1j*(self.phase+self.omega*np.arange(len(z))));self.phase=(self.phase+self.omega*len(z))%(2*np.pi)
        for stage in self.stages:
            taps,state,factor,phase=stage;z,stage[1]=lfilter(taps,[1],z,zi=state);stage[3]=(phase+len(z))%factor;z=z[(-phase)%factor::factor]
        if not len(z):return np.empty(0,dtype=np.float32)
        if self.blank:z=self.blanker.feed(z)
        z,self.zi=lfilter(self.taps,[1],z,zi=self.zi)
        if self.measure_level:
            power=(np.vdot(z,z).real/len(z))
            self.level_dbfs=10*np.log10(max(power,1e-12))
        if self.mode=='AM':audio=abs(z)
        elif self.mode in ('NFM','WFM'):audio=np.angle(z*np.conj(np.r_[self.previous,z[:-1]]));self.previous=z[-1]
        else:audio=z.real
        if self.mode=='WFM':
            if multiplex is not None:multiplex(audio)
            audio,self.deemphasis_state=lfilter([1-self.deemphasis],[1,-self.deemphasis],audio,zi=self.deemphasis_state)
        audio,self.dc=lfilter([1,-1],[1,-.995],audio,zi=self.dc)
        if self.direct_audio:out=audio.astype(np.float32)
        else:
            up=np.zeros(len(audio)*self.up);up[::self.up]=audio
            filtered,self.resample_state=lfilter(self.resample,[1],up,zi=self.resample_state)
            phase=self.resample_phase;self.resample_phase=(phase+len(up))%self.down
            out=filtered[(-phase)%self.down::self.down].astype(np.float32)
        if self.cleaner.active:out=self.cleaner.feed(out)
        return out

class Sink:
    """Nonblocking bounded audio; a failed output does not stop RF scanning."""
    def __init__(self,device=None):
        import sounddevice as sd
        self.queue=queue.Queue(10);self.pending=np.empty(0,dtype=np.float32);self.gain=1.;self.closed=False
        def callback(out,frames,timing,flags):
            out.fill(0);at=0
            while at<frames:
                if not len(self.pending):
                    try:self.pending=self.queue.get_nowait()
                    except queue.Empty:break
                count=min(frames-at,len(self.pending));out[at:at+count,0]=self.pending[:count];self.pending=self.pending[count:];at+=count
        self.level=-120.;self.output_name=str(sd.query_devices(device,'output')['name'])
        self.stream=sd.OutputStream(device=device,samplerate=48000,channels=1,dtype='float32',blocksize=960,callback=callback)
        try:self.stream.start()
        except Exception:self.stream.close();raise
    def feed(self,a,volume):
        if not len(a) or self.closed:return
        if volume<=0:
            a=np.zeros_like(a,dtype=np.float32)
            self.level=-120.
        else:
            rms=float(np.sqrt(np.mean(a*a)));target=min(3000.,.12/max(rms,.000001));self.gain=.98*self.gain+.02*target
            a=(np.tanh(a*self.gain)*min(1,volume)*.7).astype(np.float32)
            self.level=20*np.log10(max(float(np.sqrt(np.mean(a*a))),1e-6))
        try:self.queue.put_nowait(a)
        except queue.Full:
            try:self.queue.get_nowait()
            except queue.Empty:pass
            try:self.queue.put_nowait(a)
            except queue.Full:pass
    def close(self):
        self.closed=True;self.stream.stop();self.stream.close()

class Session:
    def __init__(self,settings,report,sink_factory=Sink,telemetry=None,rate=1000000,recorder=None,rds_report=None,audio_rows=None):
        self.audio_rows=audio_rows;self.row_maker=None
        self.settings=settings;self.report=report;self.sink_factory=sink_factory;self.sink=None;self.front=None;self.key=None;self.failed=False
        self.telemetry=telemetry;self.last_report=0
        self.rate=rate
        self.recorder=recorder
        self.rds_report=rds_report
        self.rds_decoder=None
        self.squelch_open=False
    def feed(self,z,center,held,focus,channel=None,record=False):
        from hf_modes import listen_bandwidth,resolve
        settings=self.settings();enabled,selection,manual,volume=settings[:4];device=settings[4] if len(settings)>4 else None
        if not enabled:
            self.close_sink()
            self.failed=False
        if not len(z) or (not enabled and not record and self.rds_report is None):
            self.close()
            return
        if len(settings)>5 and settings[5] is not None and abs(focus-settings[5])<.5:manual=(center,focus,settings[5])
        dial=manual[2] if manual and manual[:2]==(center,focus) else focus
        mode,dial,_=resolve(selection,dial,peak=manual is None or manual[:2]!=(center,focus))
        if manual and manual[:2]==(center,focus):dial=manual[2]
        favorite=settings[6] if len(settings)>6 else None
        if channel:
            dial,mode=channel['frequency'],channel['mode']
            bandwidth=channel['bandwidth']
        else:
            adjustment=settings[7] if len(settings)>7 else None
            preset=settings[8] if len(settings)>8 else 'Domyślny'
            bandwidth=listen_bandwidth(mode,dial,favorite,adjustment,preset)
        record=record and self.recorder is not None and mode in ('AM','NFM','USB','LSB')
        if self.recorder is not None and not record:self.recorder.close()
        playback=enabled and not self.failed
        squelch=settings[9] if len(settings)>9 else None
        rds_active=self.rds_report is not None and held and mode=='WFM' and 87_500_000<=dial<=108_000_000 and self.rate>=192000
        if not rds_active:self.clear_rds()
        if not record and not playback and not rds_active:return
        key=(center,dial,mode,device)
        if bandwidth is not None:key+=(bandwidth,)
        try:
            if key!=self.key:
                if self.key is None or (self.key[0],self.key[2],self.key[3])!=(center,mode,device):self.close_sink()
                self.clear_rds()
                self.front=Frontend(center,dial,mode,rate=self.rate,bandwidth=bandwidth);self.key=key
                self.squelch_open=False
            if rds_active and self.rds_decoder is None:
                from rds import Decoder
                self.rds_decoder=Decoder(self.front.demod_rate,lambda name,text:self.rds_report(dial,name,text))
            self.front.measure_level=playback and squelch is not None
            self.front.configure_dsp(settings[10] if len(settings)>10 else None)
            audio=self.front.feed(z,self.rds_decoder.feed if self.rds_decoder else None)
            if record:
                row=channel or favorite
                label=row['name'] if row and row['frequency']==dial else mode
                self.recorder.feed(audio,dial,mode,label)
            if not playback:return
            if self.audio_rows is not None and len(audio):
                if self.row_maker is None:
                    from audio_dsp import AudioRows
                    self.row_maker=AudioRows()
                rows=self.row_maker.feed(audio)
                if rows:self.audio_rows(rows,mode)
            if squelch is None:
                self.squelch_open=False
            else:
                threshold=squelch-(3 if self.squelch_open else 0)
                self.squelch_open=self.front.level_dbfs>=threshold
            if self.sink is None:self.sink=self.sink_factory() if device is None else self.sink_factory(device=device)
            self.sink.feed(audio,0 if squelch is not None and not self.squelch_open else volume)
            now=time.monotonic()
            if self.telemetry and now-self.last_report>.25:
                self.telemetry((getattr(self.sink,'level',-120.),getattr(self.sink,'output_name','Głośniki'),
                                None if squelch is None else self.squelch_open,self.front.level_dbfs));self.last_report=now
        except Exception as e:
            self.close_sink();self.failed=True;self.report(str(e))
    def close_sink(self):
        if self.sink is not None:
            try:self.sink.close()
            except Exception:pass
        self.sink=None
    def clear_rds(self):
        if self.rds_decoder is not None:
            self.rds_decoder=None
            self.rds_report(None,'','')
    def close(self):
        self.close_sink()
        self.clear_rds()
        if self.recorder is not None:self.recorder.close()
        self.front=None;self.key=None;self.row_maker=None

def outputs():
    import sounddevice as sd
    hosts=sd.query_hostapis()
    return [(i,f"{i}: {d['name']} [{hosts[d['hostapi']]['name']}]") for i,d in enumerate(sd.query_devices()) if d['max_output_channels']>0]

def test_tone(device,volume,stop):
    """Short, quiet test on the selected output, without opening the RTL."""
    import sounddevice as sd
    n=np.arange(24000);tone=(.12*max(.1,min(1,volume))*np.sin(2*np.pi*600*n/48000)).astype(np.float32)
    tone*=np.minimum(1,np.minimum(n/480,(len(n)-1-n)/480))
    with sd.OutputStream(device=device,samplerate=48000,channels=1,dtype='float32') as stream:
        for at in range(0,len(tone),960):
            if stop.is_set():break
            stream.write(tone[at:at+960,None])
