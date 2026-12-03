"""Receive-only streaming 5-bit ITA2, asynchronous RTTY."""
import numpy as np
from scipy.signal import firwin,lfilter

LETTERS='\x00E\nA SIU\rDRJNFCKTZLWHYPQOBG\x00MXV\x00'
FIGURES='\x003\n- \x07 7\r$4\x27,!:(5\x22)2#6019?&\x00./;\x00'

class Decoder:
    def __init__(self,rate=8000,mark=2125,shift=170,baud=45.45,reverse=False):
        if not 20<=baud<=300 or not 50<=shift<=1000 or not 100<=mark<rate/2-shift:raise ValueError('Sprawdź baud, ton mark i shift RTTY.')
        self.rate=rate;self.mark=mark;self.shift=shift;self.baud=baud;self.reverse=reverse
        self.taps=firwin(129,min(baud*1.2,shift*.4),fs=rate)
        self.zis=[np.zeros(128,dtype=complex),np.zeros(128,dtype=complex)];self.phase=0
        self.pending=np.empty(0);self.frame=max(1,round(rate*.001));self.clock=0.;self.next=None;self.bits=[];self.previous=True
        self.figures=False;self.text='';self.errors=0
        self.power_state=np.zeros(128);self.quality_pending=np.empty(0)
    def feed(self,data):
        a=np.asarray(data).reshape(-1);n=np.arange(len(a))+self.phase;energies=[]
        for i,freq in enumerate((self.mark,self.mark+self.shift)):
            z=a*np.exp(-2j*np.pi*freq*n/self.rate);z,self.zis[i]=lfilter(self.taps,[1],z,zi=self.zis[i]);energies.append(abs(z)**2)
        self.phase=(self.phase+len(a))%self.rate
        power=energies[0]+energies[1]
        metric=np.where(power>.000001,(energies[0]-energies[1])/(power+1e-12),1.)
        reference,self.power_state=lfilter(self.taps,[1],abs(a)**2,zi=self.power_state)
        quality=power>np.maximum(.000001,np.maximum(reference,0)*.12)
        if self.reverse:metric=-metric
        m=np.concatenate((self.pending,metric));count=len(m)//self.frame;self.pending=m[count*self.frame:]
        q=np.concatenate((self.quality_pending,quality));self.quality_pending=q[count*self.frame:]
        before=len(self.text)
        for v,good in zip(m[:count*self.frame].reshape(-1,self.frame).mean(axis=1),q[:count*self.frame].reshape(-1,self.frame).mean(axis=1)):
            self.clock+=self.frame/self.rate
            if good<.8:
                self.next=None;self.bits=[];self.previous=True;continue
            bit=v>=0
            if self.next is None:
                if self.previous and not bit:self.next=self.clock+.5/self.baud;self.bits=[]
            elif self.clock>=self.next:
                if not self.bits:
                    if bit:self.next=None
                    else:self.bits=[0];self.next+=1/self.baud
                elif len(self.bits)<=5:self.bits.append(int(bit));self.next+=1/self.baud
                else:
                    if bit:
                        code=sum(b<<i for i,b in enumerate(self.bits[1:]))
                        if code==31:self.figures=False
                        elif code==27:self.figures=True
                        else:
                            c=(FIGURES if self.figures else LETTERS)[code]
                            if c!='\x00':self.text+=c
                    else:self.errors+=1
                    self.next=None
            self.previous=bit
        return self.text[before:]
    def finish(self):return self.text

class Audio:
    """Stateful integer decimation to 8/12 kHz, real audio or positive-sideband I/Q."""
    def __init__(self,rate,target=8000,iq=False,offset=0):
        self.bridge=None
        if rate==1000000 and target==12000:
            # Keep the RTL acquisition identical to the scanner. Convert 1 MS/s
            # through 8 kHz to 12 kHz without resetting phase at USB block edges.
            self.bridge=Audio(rate,8000,iq,offset)
            self.bridge_taps=firwin(129,3400,fs=24000)*3
            self.bridge_state=np.zeros(128);self.bridge_phase=0
            return
        if rate%target:raise ValueError(f'Próbkowanie musi być wielokrotnością {target} Hz (np. 48000, 96000 lub 192000).')
        self.rate=rate;self.target=target;self.iq=iq;self.offset=offset;self.phase=0.;self.stages=[];factor=rate//target;fs=rate
        while factor>1:
            f=next((x for x in range(min(10,factor),1,-1) if factor%x==0),factor)
            taps=firwin(129,.42*fs/f,fs=fs);self.stages.append([taps,np.zeros(128,dtype=complex),f,0]);fs//=f;factor//=f
        if iq:
            # Select positive sideband before real audio; do not fold LSB into USB.
            taps=firwin(257,1700,fs=target)*np.exp(2j*np.pi*1800*np.arange(257)/target)
            self.stages.append([taps,np.zeros(256,dtype=complex),1,0])
    def feed(self,data):
        if not len(data):return np.empty(0)
        if self.bridge is not None:
            audio=self.bridge.feed(data);up=np.zeros(len(audio)*3);up[::3]=audio
            if not len(up):return np.empty(0)
            out,self.bridge_state=lfilter(self.bridge_taps,[1],up,zi=self.bridge_state)
            phase=self.bridge_phase;self.bridge_phase=(phase+len(up))%2
            return out[(-phase)%2::2]
        z=np.asarray(data).reshape(-1).astype(complex)
        if self.iq and self.offset:
            omega=2*np.pi*self.offset/self.rate;z*=np.exp(-1j*(self.phase+omega*np.arange(len(z))));self.phase=(self.phase+omega*len(z))%(2*np.pi)
        for stage in self.stages:
            if not len(z):return np.empty(0)
            taps,zi,f,phase=stage;z,stage[1]=lfilter(taps,[1],z,zi=zi);start=(-phase)%f;stage[3]=(phase+len(z))%f;z=z[start::f]
        return z.real
