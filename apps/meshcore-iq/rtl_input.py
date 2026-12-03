"""RTL-SDR Blog helper process; streaming U8 IQ -> channel at 250 ksps."""
import os, sys, subprocess, threading, shutil, time
from pathlib import Path
import numpy as np
from collections import deque
from scipy.signal import firwin, lfilter

def raw_iq(raw):
    a=np.frombuffer(raw,dtype=np.uint8).astype(np.float32)
    return (a[::2]-127.5+1j*(a[1::2]-127.5))/128

class Channel:
    """1 MS/s U8 I/Q -> channel centred at DC, decimated to 1 MS/s / factor.

    Float32 polyphase path: only kept output samples are filtered and the
    -fs/8 mixer uses an 8-entry table (about 4x less work at BW <= 125 kHz).
    """
    def __init__(self,bw=62500):
        from fast_dsp import Decimator, Mixer8
        self.factor=4 if bw<=125000 else (2 if bw==250000 else 1)
        self.taps=firwin(129,{4:100000,2:200000,1:350000}[self.factor],fs=1000000)
        self.mixer=Mixer8()
        self.decimator=Decimator(self.taps,self.factor)
    def feed(self, data):
        from fast_dsp import u8_iq
        return self.decimator.feed(self.mixer.feed(u8_iq(data)))

def executable():
    override=os.environ.get('RADIOMESH_RTL_SDR')
    if override:return Path(override).expanduser()
    if os.name!='nt':
        found=shutil.which('rtl_sdr')
        if found:return Path(found)
        for candidate in ('/opt/homebrew/bin/rtl_sdr','/usr/local/bin/rtl_sdr','/usr/bin/rtl_sdr'):
            if Path(candidate).is_file():return Path(candidate)
        raise RuntimeError('Zainstaluj rtl_sdr z obsługą V4 albo ustaw RADIOMESH_RTL_SDR na ścieżkę programu.')
    if getattr(sys,'frozen',False):
        from platform_paths import resource
        return resource('rtl-sdr/rtl_sdr.exe')
    return Path(__file__).resolve().parents[2]/'tools/rtl-sdr-v4/bin/x64/rtl_sdr.exe'

def bias_executable():
    override=os.environ.get('RADIOMESH_RTL_BIAST')
    if override:return Path(override).expanduser()
    candidate=executable().with_name('rtl_biast.exe' if os.name=='nt' else 'rtl_biast')
    if candidate.is_file():return candidate
    found=shutil.which('rtl_biast')
    return Path(found) if found else None

def set_bias(index,enabled,on_log):
    helper=bias_executable()
    if helper is None or not helper.is_file():
        if enabled:raise RuntimeError('Brak rtl_biast. Zainstaluj narzędzia RTL-SDR Blog albo ustaw RADIOMESH_RTL_BIAST.')
        on_log('RTL: brak rtl_biast — nie można ustawić Bias-Tee OFF.\n');return
    result=subprocess.run([str(helper),'-d',str(index),'-b','1' if enabled else '0'],
        capture_output=True,timeout=10,creationflags=0x08000000 if os.name=='nt' else 0)
    details=(result.stdout+result.stderr).decode('utf-8',errors='replace').strip()
    if details:on_log('RTL Bias-Tee: '+details+'\n')
    if result.returncode:raise RuntimeError('Nie udało się ustawić Bias-Tee. '+details)
    on_log('RTL: Bias-Tee '+('ON' if enabled else 'OFF')+' (polecenie wykonane).\n')

def stream_process(args,stop,on_raw,on_log,block_bytes=20000,timeout=5,bias_index=None,biastee=False):
    if stop.is_set():return 0
    try:
        if bias_index is not None:set_bias(bias_index,biastee,on_log)
        if stop.is_set():return 0
        return _stream_process(args,stop,on_raw,on_log,block_bytes,timeout)
    finally:
        if bias_index is not None and biastee:
            try:set_bias(bias_index,False,on_log)
            except Exception as error:on_log('RTL: BŁĄD wyłączenia Bias-Tee: '+str(error)+'\n')

def _stream_process(args,stop,on_raw,on_log,block_bytes=20000,timeout=5):
    """Own helper only: bound silence, cancellation and process cleanup."""
    proc=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          creationflags=0x08000000 if os.name=='nt' else 0)
    finished=threading.Event();last_data=[time.monotonic()];stalled=threading.Event();hardware_log=deque(maxlen=30)
    def failure(message):
        error=RuntimeError(message);error.rtl_log=list(hardware_log);return error
    def stderr():
        for line in iter(proc.stderr.readline,b''):
            text=line.decode('utf-8',errors='replace');hardware_log.append(text);on_log('RTL: '+text)
    def terminate():
        if proc.poll() is None:proc.terminate()
        try:proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill();proc.wait(timeout=2)
    def cancel():
        while not finished.wait(.1):
            silence=time.monotonic()-last_data[0]>timeout
            if stop.is_set() or silence:
                if silence and not stop.is_set():
                    stalled.set();on_log(f'RTL: brak próbek przez {timeout:g} s — zamykanie procesu odbiornika.\n')
                terminate()
                return
    threading.Thread(target=stderr,daemon=True).start()
    threading.Thread(target=cancel,daemon=True).start()
    count=0
    try:
        while not stop.is_set():
            data=proc.stdout.read(block_bytes)
            if len(data)!=block_bytes:
                if stalled.is_set():raise failure('RTL-SDR nie dostarcza próbek. Odbiór zatrzymany; sprawdź USB i uruchom Start ponownie.')
                if not stop.is_set():raise failure('RTL-SDR przerwał odczyt. Sprawdź log RTL, uprawnienia USB i zamknij inne programy SDR. Windows wymaga WinUSB.')
                break
            last_data[0]=time.monotonic();on_raw(data);count+=1
        return count
    finally:
        finished.set()
        terminate();proc.stdout.close();proc.stderr.close()

def receive(cfg,stop,on_block,on_log,on_quality=None):
    exe=executable()
    if not exe.exists():raise RuntimeError('Brak rtl-sdr/rtl_sdr.exe. Wypakuj cały folder programu.')
    # Each I/Q sample uses two bytes. At 1 MS/s this buffer fills in about 33 ms.
    args=[str(exe),'-d',str(cfg['rtl_index']),'-f',str(cfg['frequency']-125000),
          '-s','1000000','-g',str(cfg['gain']),'-p',str(cfg['ppm']),'-b','65536','-']
    if cfg.get('multi_mode','Pojedynczy preset')!='Pojedynczy preset':
        from multi_eu868 import WideChannel
        channel=WideChannel()
    else:channel=Channel(cfg['bw'])
    trace=None
    if cfg.get('rtl_trace_folder'):
        from rtl_trace import Trace
        output_rate=500000 if cfg.get('multi_mode','Pojedynczy preset')!='Pojedynczy preset' else 1000000//channel.factor
        trace=Trace(cfg['rtl_trace_folder'],cfg,output_rate,seconds=cfg.get('rtl_diagnostic_seconds',30))
        on_log('Diagnostyka RTL: zapis do '+str(trace.folder)+f" (maks. {trace.info['limit_seconds']:g} s; "+('przed i po filtracji' if trace.save_raw else 'I/Q po filtracji')+').\n')
    announced=False
    def block(raw):
        nonlocal announced
        if on_quality:on_quality(raw)
        z=channel.feed(raw)
        if trace:
            trace.feed(raw,z)
            if trace.closed and not announced:on_log(f"Diagnostyka RTL: zakończono zapis {trace.info['limit_seconds']:g} s próbek; odbiór trwa dalej.\n");announced=True
        on_block(z)
    try:return stream_process(args,stop,block,on_log,bias_index=cfg['rtl_index'],biastee=cfg.get('biastee',False))
    finally:
        if trace:trace.close()
