"""LoRa PHY C ABI loaded in the isolated decoder process."""
import ctypes as ct
import math,sys,threading
from pathlib import Path
import numpy as np
from scipy.signal import resample_poly

class Frame(ct.Structure):
    _fields_=[('size',ct.c_uint32),('coding_rate',ct.c_uint32),('sync_word',ct.c_uint32),('inverted',ct.c_uint32),('preamble_symbols',ct.c_uint32),('reserved',ct.c_uint32),
        ('data_start',ct.c_uint64),('carrier_bins',ct.c_double),('timing_offset',ct.c_double),('clock_error',ct.c_double),('payload',ct.c_uint8*256)]
class Stats(ct.Structure):
    _fields_=[(name,ct.c_uint64) for name in ('preambles','delimiters','timings','headers','crc_failures','accepted')]

def library_path():
    from platform_paths import resource
    return resource('radiomesh_lora_dsp.dll' if sys.platform=='win32' else ('radiomesh_lora_dsp.dylib' if sys.platform=='darwin' else 'radiomesh_lora_dsp.so'))

class Engine:
    def __init__(self,path=None):
        self.lib=ct.CDLL(str(path or library_path()))
        self.lib.rm_lora_abi_version.restype=ct.c_uint32
        if self.lib.rm_lora_abi_version()!=1:raise RuntimeError('Nieobsługiwana wersja ABI silnika LoRa C++.')
        self.lib.rm_lora_decode.argtypes=[ct.POINTER(ct.c_float),ct.c_uint64,ct.c_uint32,ct.c_uint32,ct.c_double,ct.POINTER(Frame),ct.c_uint32,ct.POINTER(Stats)]
        self.lib.rm_lora_decode.restype=ct.c_int32
        self.lib.rm_lora_last_error.restype=ct.c_char_p
    def decode(self,z,rate,bw,sf):
        if rate<8000 or bw not in (62500,125000,250000,500000) or sf not in range(7,13):raise ValueError('Niepoprawne parametry silnika C++.')
        g=math.gcd(int(rate),int(bw))
        samples=np.asarray(z,dtype=np.complex64)
        if samples.ndim!=1:raise ValueError('Wymagany jednowymiarowy strumień I/Q.')
        if rate!=bw:samples=resample_poly(samples,bw//g,rate//g)
        samples=np.ascontiguousarray(samples,dtype=np.complex64)
        if not np.isfinite(samples).all():raise ValueError('Próbki I/Q zawierają NaN/Inf.')
        out=(Frame*1024)();stats=Stats()
        n=self.lib.rm_lora_decode(samples.ctypes.data_as(ct.POINTER(ct.c_float)),len(samples),sf,int((1<<sf)/bw>=.016),8.,out,1024,ct.byref(stats))
        if n<0:raise RuntimeError((self.lib.rm_lora_last_error() or b'Native LoRa error').decode('utf-8',errors='replace'))
        frames=[]
        for f in out[:n]:
            if not 0<f.size<=255:raise RuntimeError('Niepoprawna długość wyniku C++.')
            frames.append(dict(raw=bytes(f.payload[:f.size]),sync=int(f.sync_word),cr=int(f.coding_rate),
                inverted=bool(f.inverted),offset_s=f.data_start/bw,cfo_hz=f.carrier_bins*bw/(1<<sf),pre_len=int(f.preamble_symbols)))
        return frames,{k:int(getattr(stats,k)) for k,_ in Stats._fields_}

_local=threading.local()
def engine():
    if not hasattr(_local,'engine'):_local.engine=Engine()
    return _local.engine
