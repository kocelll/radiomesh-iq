"""Store the exact complex samples supplied to the session decoder."""
import json
import math
from pathlib import Path

import numpy as np

MAX_BYTES=128*1024*1024


def save_capture(folder,samples,metadata):
    folder.mkdir(parents=True,exist_ok=True)
    temporary=folder/'iq.npy.tmp'
    try:
        (folder/'input.json').write_text(metadata,encoding='utf-8')
        with temporary.open('wb') as output:
            np.save(output,samples,allow_pickle=False)
        temporary.replace(folder/'iq.npy')
    finally:
        temporary.unlink(missing_ok=True)


def capture_info(path):
    metadata=path.with_name('input.json')
    if metadata.stat().st_size>65536:
        raise ValueError('Metadane fragmentu są za duże.')
    data=json.loads(metadata.read_text(encoding='utf-8'))
    rate=data['sample_rate']
    if type(rate) is not int or not 8000<=rate<=10000000:
        raise ValueError('Nieprawidłowe próbkowanie fragmentu.')
    return data


def read_capture(path):
    path=Path(path)
    metadata=capture_info(path)
    center=metadata['config']['frequency']
    if type(center) not in (int,float) or not math.isfinite(center):
        raise ValueError('Nieprawidłowy środek RF fragmentu.')
    if path.stat().st_size>MAX_BYTES+1024:
        raise ValueError('Fragment przekracza 128 MB.')
    samples=np.load(path,allow_pickle=False,mmap_mode='r')
    if samples.ndim!=1 or not len(samples) or samples.dtype.kind!='c' or samples.nbytes>MAX_BYTES:
        raise ValueError('Oczekiwano jednowymiarowych próbek zespolonych I/Q.')
    return samples,metadata['sample_rate'],center


def show_preview(parent,path,on_replay=None):
    import tkinter as tk
    from tkinter import messagebox,ttk
    from spectrum import Spectrum
    from spectrum_render import PREVIEW_SAMPLES

    samples,rate,center=read_capture(path)
    cfg=capture_info(path)['config']
    swap=cfg.get('swap') is True
    bandwidth=25000 if cfg.get('protocol')=='aprs_afsk' else cfg.get('bw',0)
    if type(bandwidth) not in (int,float) or not 0<=bandwidth<=rate:bandwidth=0
    offset=cfg.get('offset',0)
    if type(offset) not in (int,float) or not abs(offset)<rate/2:offset=0

    window=tk.Toplevel(parent)
    window.title(f'Widmo zapisanego I/Q · {path.parent.name}')
    window.geometry('950x560')
    ttk.Label(window,text='Przesuń suwak, aby obejrzeć inny moment. Kliknij sygnał na widmie, aby wybrać częstotliwość dekodowania.',wraplength=880).pack(fill='x',padx=8,pady=6)
    spectrum=Spectrum(window,waterfall=False)
    spectrum.pack(fill='both',expand=True,padx=8)
    footer=ttk.Frame(window,padding=8)
    footer.pack(fill='x')
    readout=tk.StringVar(window)
    ttk.Label(footer,textvariable=readout).pack(anchor='w')
    position=tk.DoubleVar(window,value=0)
    duration=len(samples)/rate
    last_start=max(0,len(samples)-PREVIEW_SAMPLES)

    def refresh(value=None):
        start=min(last_start,round(position.get()*rate))
        spectrum.update_signal(samples[start:start+PREVIEW_SAMPLES],rate,dict(frequency=center,offset=offset,bw=bandwidth,swap=swap))
        readout.set(f'{start/rate:.3f} / {duration:.3f} s · wybrane {(center+offset)/1e6:.6f} MHz · przesunięcie {offset:+.0f} Hz')

    def tune(hz):
        nonlocal offset
        offset=round(hz)
        refresh()

    def replay():
        try:on_replay(path,offset=offset,input_swap=swap)
        except (OSError,ValueError,KeyError,TypeError) as error:
            messagebox.showerror('Ponowne dekodowanie',str(error),parent=window)
        else:window.destroy()

    def close_samples(event):
        nonlocal samples
        if event.widget is window:
            spectrum.on_tune=None
            samples=None

    slider=ttk.Scale(footer,from_=0,to=last_start/rate,variable=position,command=refresh)
    slider.pack(fill='x',pady=5)
    if not last_start:slider.state(['disabled'])
    ttk.Button(footer,text='Dekoduj na wybranej częstotliwości',command=replay,state='normal' if on_replay else 'disabled').pack(side='left')
    ttk.Button(footer,text='Zamknij',command=window.destroy).pack(side='right')
    spectrum.on_tune=tune
    window.bind('<Destroy>',close_samples,add='+')
    refresh()
    return window
