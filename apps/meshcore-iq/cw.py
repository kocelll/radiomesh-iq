"""Streaming CW tone envelope and Morse timing. No radio transmission."""
from collections import deque
import numpy as np
from scipy.signal import firwin,lfilter

MORSE=dict(zip('.- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. -- -. --- .--. --.- .-. ... - ..- ...- .-- -..- -.-- --..'.split(),'ABCDEFGHIJKLMNOPQRSTUVWXYZ'))
MORSE.update(dict(zip('----- .---- ..--- ...-- ....- ..... -.... --... ---.. ----.'.split(),'0123456789')))
MORSE.update({'.-.-.-':'.','--..--':',','..--..':'?','-..-.':'/','-...-':'=','.-.-.':'+','-....-':'-','.--.-.':'@'})

class Decoder:
    def __init__(self,rate=48000,tone=700,wpm=20,auto=True,iq=False,offset=0):
        if not 8000<=rate<=2000000:raise ValueError('Próbkowanie: 8000–2000000 Hz.')
        if not 5<=wpm<=60:raise ValueError('Tempo: 5–60 WPM.')
        if not 100<=tone<=2000 or (not iq and tone>=rate/2):raise ValueError('Ton: 100–2000 Hz.')
        if iq and abs(offset)>=rate/2:raise ValueError('Przesunięcie CW musi mieścić się w paśmie I/Q.')
        self.rate=rate;self.freq=offset if iq else tone;self.unit=1.2/wpm;self.auto=auto;self.iq=iq
        self.phase=0.;self.stages=[];fs=float(rate)
        # Stateful filtering/decimation, including phase across arbitrary input chunks.
        while fs>16000:
            factor=min(8,max(2,int(fs/8000)))
            taps=firwin(129,.4*fs/factor,fs=fs)
            self.stages.append([taps,np.zeros(len(taps)-1,dtype=complex),factor,0])
            fs/=factor
        taps=firwin(257,100,fs=fs)
        self.stages.append([taps,np.zeros(len(taps)-1,dtype=complex),1,0])
        self.fs=fs;self.frame=max(1,round(fs*.005));self.pending=np.empty(0)
        self.history=deque(maxlen=400);self.state=False;self.duration=0.;self.symbols=[];self.char_done=False;self.word_done=False
        self.invalid=False;self.threshold=0.002;self.frames=0
        self.text='';self.marks=deque(maxlen=20);self.samples=0
    @property
    def wpm(self):return 1.2/self.unit
    def feed(self,data):
        z=np.asarray(data).reshape(-1)
        if not len(z):return ''
        z=np.nan_to_num(z).astype(complex)
        omega=2*np.pi*self.freq/self.rate
        z*=np.exp(-1j*(self.phase+omega*np.arange(len(z))))
        self.phase=(self.phase+omega*len(z))%(2*np.pi);self.samples+=len(z)
        for stage in self.stages:
            taps,zi,factor,phase=stage
            z,stage[1]=lfilter(taps,[1],z,zi=zi)
            start=(-phase)%factor;stage[3]=(phase+len(z))%factor;z=z[start::factor]
        env=np.concatenate((self.pending,np.abs(z)));count=len(env)//self.frame
        self.pending=env[count*self.frame:];before=len(self.text)
        for value in env[:count*self.frame].reshape(-1,self.frame).mean(axis=1):self.tick(float(value),self.frame/self.fs)
        return self.text[before:]
    def tick(self,value,dt):
        self.history.append(value)
        self.frames+=1
        if self.frames % 8 == 1:
            h=np.asarray(self.history)
            floor=np.percentile(h,25)
            peak=np.percentile(h,95)
            self.threshold=max(.002,floor*4,peak*.27)
        if self.frames <= 24:
            return
        # Hysteresis keeps a keyed tone intact through small amplitude changes.
        active=value>self.threshold*(.72 if self.state else 1)
        if active==self.state:self.duration+=dt
        else:
            if self.state:
                length=self.duration
                acquiring=self.auto and not self.marks
                if (.30 if acquiring else .45)*self.unit<=length<=max(4.7*self.unit,.75 if acquiring else 0):
                    if self.auto:
                        candidate=length/3 if length>self.unit*1.8 else length
                        if not self.marks:self.unit=candidate
                        self.marks.append(length)
                        shortest=min(self.marks)
                        if shortest<self.unit*1.8:candidate=shortest
                        self.unit=np.clip(.5*self.unit+.5*candidate,1.2/60,1.2/5)
                    self.symbols.append(length)
                    self.invalid |= len(self.symbols)>6
                elif length>self.unit:
                    self.invalid=True
                self.char_done=False;self.word_done=False
            elif self.auto and self.symbols and len(self.marks)==1:
                # The first dash can look like a dot at a much slower speed.
                # An intervening short gap resolves that ambiguity.
                mark=self.symbols[-1]
                if .2*mark<=self.duration<=.55*mark:
                    self.unit=float(np.clip(mark/3,1.2/60,1.2/5))
            self.state=active;self.duration=dt
        if not self.state:
            if self.duration>self.unit*2.2 and not self.char_done:self.commit();self.char_done=True
            if self.duration>self.unit*5.5 and not self.word_done:
                if self.text and not self.text.endswith(' '):self.text+=' '
                self.word_done=True
    def commit(self):
        if not self.invalid:
            code=''.join('-' if length>self.unit*1.9 else '.' for length in self.symbols)
            self.text+=MORSE.get(code,'')
        self.symbols.clear();self.invalid=False
    def finish(self):
        # Supply trailing silence to flush filters, mark and final character.
        self.feed(np.zeros(int(self.rate*max(1,self.unit*8))))
        self.commit();return self.text.rstrip()
