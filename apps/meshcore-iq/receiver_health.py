"""Input full-scale metrics, not calibrated RF power or a decoding verdict."""
import time,threading
import numpy as np

CLIPPING_WARNING_PERCENT=1.0

class Monitor:
    def __init__(self):self.lock=threading.Lock();self.reset()
    def reset(self):
        with self.lock:self.latest=None;self.at=0;self.last_measure=0;self.gaps=0;self.errors=0;self.reason='';self.cpu=None
    def decode_metrics(self,cpu_s,wall_s):
        import math
        if not all(isinstance(x,(int,float)) and math.isfinite(x) and x>=0 for x in (cpu_s,wall_s)) or wall_s<=0:return
        with self.lock:self.cpu=(cpu_s,wall_s)
    def gap(self,reason):
        with self.lock:self.gaps+=1;self.reason=str(reason)[:160]
    def input_counters(self):
        with self.lock:
            return {'Zgłoszone przerwy wejścia': self.gaps, 'Błędy wejścia': self.errors}
    def failure(self,reason):
        with self.lock:self.errors+=1;self.reason=str(reason)[:160]
    def feed(self,data,raw_u8=False):
        now=time.monotonic()
        with self.lock:
            self.at=now
            if now-self.last_measure<.2:return
            self.last_measure=now
        a=np.frombuffer(data,dtype=np.uint8).astype(np.float32) if raw_u8 else np.asarray(data)
        if raw_u8:a=(a-127.5)/128
        if np.iscomplexobj(a):a=np.stack((a.real,a.imag),axis=-1)
        a=np.asarray(a).reshape(-1);a=a[np.isfinite(a)]
        if not len(a):
            with self.lock:self.latest=None
            return
        peak=float(np.max(np.abs(a)));rms=float(np.sqrt(np.mean(np.square(a.astype(np.float64)))))
        with self.lock:self.latest=(20*np.log10(max(rms,1e-8)),20*np.log10(max(peak,1e-8)),100*float(np.mean(np.abs(a)>=.99)))
    def level_measurement(self):
        with self.lock:
            if self.latest is not None and time.monotonic()-self.last_measure<2:
                return self.latest
        return None
    def input_summary(self):
        with self.lock:latest,at,gaps,errors,reason=self.latest,self.at,self.gaps,self.errors,self.reason
        if latest is None:level='Poziom wejścia: brak pomiaru'
        else:
            rms,peak,clipped=latest
            level=f'Wejście: RMS {rms:.1f} dBFS · szczyt {peak:.1f} dBFS · przy granicy skali {clipped:.2f}%'
            if clipped>=CLIPPING_WARNING_PERCENT:level+=' · możliwe przesterowanie — sprawdź gain'
        age=f'{max(0,time.monotonic()-at):.1f} s' if at else '—'
        result=level+f'\nOstatni blok: {age} temu · zgłoszone przerwy audio/bufora: {gaps} · błędy wejścia: {errors}'
        return result+(f'\nOstatnie zgłoszenie: {reason}' if reason else '')
    def summary(self,queue_size=None,queue_bytes=0,busy=False,decode_s=None,drops=0,*,latency=None):
        decoder=f'Kolejka dekodera: {queue_size} · {queue_bytes/1048576:.1f} MB / 128 MB · '+('dekodowanie trwa' if busy else 'dekoder wolny')+f' · pominięte fragmenty: {drops}' if queue_size is not None else 'Dekodowanie strumieniowe; brak osobnej kolejki fragmentów.'
        if queue_size is not None and (queue_size>=51 or queue_bytes>=.8*128*1048576):decoder+=' · DUŻE OBCIĄŻENIE KOLEJKI'
        if latency is not None:
            capture,seconds,records,waiting,decoding=latency
            decoder+=f'\nFragment {capture}: od przekazania próbek do wyniku {seconds:.3f} s · liczba ramek: {records}'
            decoder+=f'\nOczekiwanie w kolejce: {waiting:.3f} s · dekodowanie: {decoding:.3f} s'
        with self.lock:cpu=self.cpu
        cpu_text=f'\nOstatni pomiar dekodera: CPU {cpu[0]:.3f} s / praca {cpu[1]:.3f} s · {100*cpu[0]/cpu[1]:.0f}% jednego rdzenia podczas obróbki (bez GUI i przerw w nasłuchu).' if cpu else ''
        return self.input_summary()+'\n'+decoder+(f' · ostatnie dekodowanie {decode_s:.3f} s' if decode_s is not None and latency is None else '')+cpu_text+'\ndBFS opisuje skalę próbek, nie moc w dBm. Nasycenie jest wskazówką; niski poziom nie potwierdza braku sygnału.'

def popup(parent,variable):
    import tkinter as tk
    from tkinter import ttk
    window=tk.Toplevel(parent);window.title('RadioMesh IQ — stan odbiornika');window.geometry('900x320')
    label=ttk.Label(window,textvariable=variable,wraplength=860,padding=16,justify='left');label.pack(fill='both',expand=True)
    window.bind('<Configure>',lambda e:label.configure(wraplength=max(250,window.winfo_width()-40)))
    ttk.Button(window,text='Zamknij',command=window.destroy).pack(anchor='e',padx=12,pady=6)
