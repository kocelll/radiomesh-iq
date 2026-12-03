"""SDRplay API 3.15 ABI. Used only by the isolated USB helper process.

Interface layouts: SDRplay API specification 3.15, sections 2 and 6.
https://sdrplay.com/wp-content/uploads/2026/04/SDRplay_API_Specification_v3.15.pdf
No vendor DLL is distributed; install SDRplay's API/service separately.
"""
import ctypes as C
import ctypes.util
import os,sys,time,queue,threading,math
from pathlib import Path
import numpy as np

I=C.c_int32;U=C.c_uint32;B=C.c_ubyte;D=C.c_double;P=C.c_void_p

class Device(C.Structure):
    _fields_=[('serial',C.c_char*64),('hw',B),('tuner',I),('duo_mode',I),('valid',B),('duo_rate',D),('handle',P)]
class Fs(C.Structure):_fields_=[('hz',D),('sync',B),('recal',B)]
class GainValues(C.Structure):_fields_=[('current',C.c_float),('maximum',C.c_float),('minimum',C.c_float)]
class Gain(C.Structure):_fields_=[('gr',I),('lna',B),('sync',B),('minimum',I),('values',GainValues)]
class Rf(C.Structure):_fields_=[('hz',D),('sync',B)]
class DcTuner(C.Structure):_fields_=[('cal',B),('speed',B),('track',I),('refresh',I)]
class Tuner(C.Structure):_fields_=[('bw',I),('if_type',I),('lo',I),('gain',Gain),('rf',Rf),('dc',DcTuner)]
class Dc(C.Structure):_fields_=[('dc',B),('iq',B)]
class Decimation(C.Structure):_fields_=[('enabled',B),('factor',B),('wide',B)]
class Agc(C.Structure):
    _fields_=[('enabled',I),('setpoint',I),('attack',C.c_ushort),('decay',C.c_ushort),('delay',C.c_ushort),('threshold',C.c_ushort),('sync',I)]
class Control(C.Structure):_fields_=[('dc',Dc),('decimation',Decimation),('agc',Agc),('adsb',I)]
class Rsp1aDev(C.Structure):_fields_=[('notch',B),('dab',B)]
class Rsp2Dev(C.Structure):_fields_=[('reference',B)]
class DuoDev(C.Structure):_fields_=[('reference',I)]
class DxDev(C.Structure):_fields_=[('hdr',B),('bias',B),('antenna',I),('notch',B),('dab',B)]
class Rsp1aRx(C.Structure):_fields_=[('bias',B)]
class Rsp2Rx(C.Structure):_fields_=[('bias',B),('am_port',I),('antenna',I),('notch',B)]
class DuoReset(C.Structure):_fields_=[('gain',B),('rf',B)]
class DuoRx(C.Structure):_fields_=[('bias',B),('am_port',I),('am_notch',B),('notch',B),('dab',B),('reset',DuoReset)]
class Rx(C.Structure):_fields_=[('tuner',Tuner),('control',Control),('rsp1a',Rsp1aRx),('rsp2',Rsp2Rx),('duo',DuoRx),('dx_bw',I)]
class Sync(C.Structure):_fields_=[('sample',U),('period',U)]
class Reset(C.Structure):_fields_=[('gain',B),('rf',B),('fs',B)]
class DevParams(C.Structure):
    _fields_=[('ppm',D),('fs',Fs),('sync',Sync),('reset',Reset),('transfer',I),('samples',U),('rsp1a',Rsp1aDev),('rsp2',Rsp2Dev),('duo',DuoDev),('dx',DxDev)]
class Params(C.Structure):_fields_=[('device',C.POINTER(DevParams)),('a',C.POINTER(Rx)),('b',C.POINTER(Rx))]
class StreamInfo(C.Structure):_fields_=[('first',U),('gain_changed',I),('rf_changed',I),('fs_changed',I),('samples',U)]
STREAM=C.CFUNCTYPE(None,C.POINTER(C.c_short),C.POINTER(C.c_short),C.POINTER(StreamInfo),U,U,P)
EVENT=C.CFUNCTYPE(None,I,I,P,P)
class Callbacks(C.Structure):_fields_=[('a',STREAM),('b',STREAM),('event',EVENT)]

MODELS={1:'RSP1',255:'RSP1A',2:'RSP2',3:'RSPduo',4:'RSPdx',6:'RSP1B',7:'RSPdxR2'}

def library_paths():
    override=os.environ.get('RADIOMESH_SDRPLAY_API')
    if override:return [str(Path(override).expanduser())]
    paths=[]
    if os.name=='nt':
        import winreg
        for view in (winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SOFTWARE\SDRplay\Service\API',0,winreg.KEY_READ|view) as key:
                    paths.append(str(Path(winreg.QueryValueEx(key,'Install_Dir')[0])/'x64/sdrplay_api.dll'))
            except OSError:pass
        for base in (Path(os.environ.get('ProgramFiles','C:/Program Files'))/'SDRplay',Path('C:/Program Files/SDRplay/API')):
            paths.append(str(base/'x64/sdrplay_api.dll'))
    else:
        found=C.util.find_library('sdrplay_api')
        if found:paths.append(found)
        paths.extend(['/usr/local/lib/libsdrplay_api.so','/usr/local/lib/libsdrplay_api.dylib','/opt/homebrew/lib/libsdrplay_api.dylib'])
    return list(dict.fromkeys(paths))

class Api:
    def __init__(self,dll=None):
        self.directories=[];self.dll=dll
        if C.sizeof(P)!=8:raise RuntimeError('SDRplay: wymagany proces 64-bit.')
        if self.dll is None:
            for path in library_paths():
                try:
                    if os.name=='nt' and Path(path).is_file():self.directories.append(os.add_dll_directory(str(Path(path).parent)))
                    self.dll=C.CDLL(path);break
                except OSError:continue
        if self.dll is None:raise RuntimeError('Brak SDRplay API 3.15 (64-bit). Zainstaluj API i usługę ze strony sdrplay.com/hardware-api/. Nie używaj Zadig dla RSP. Możesz wskazać bibliotekę przez RADIOMESH_SDRPLAY_API.')
        signatures={'Open':([],I),'Close':([],I),'ApiVersion':([C.POINTER(C.c_float)],I),
            'LockDeviceApi':([],I),'UnlockDeviceApi':([],I),'GetDevices':([C.POINTER(Device),C.POINTER(U),U],I),
            'SelectDevice':([C.POINTER(Device)],I),'ReleaseDevice':([C.POINTER(Device)],I),
            'GetDeviceParams':([P,C.POINTER(C.POINTER(Params))],I),'Init':([P,C.POINTER(Callbacks),P],I),
            'Uninit':([P],I),'Update':([P,I,U,U],I),'GetErrorString':([I],C.c_char_p)}
        for name,(args,result) in signatures.items():
            fn=getattr(self.dll,'sdrplay_api_'+name);fn.argtypes=args;fn.restype=result;setattr(self,name,fn)
    def check(self,code,action):
        if code:
            text=(self.GetErrorString(code) or b'unknown').decode('utf-8',errors='replace')
            raise RuntimeError(f'SDRplay: {action}: {text} ({code}). Sprawdź usługę SDRplay API i zamknij inne programy używające RSP.')
    def open(self):
        self.check(self.Open(),'otwarcie API')
        try:
            version=C.c_float();self.check(self.ApiVersion(C.byref(version)),'wersja API')
            if round(version.value,2)!=3.15:raise RuntimeError(f'SDRplay: ten interfejs wymaga API 3.15, wykryto {version.value:.2f}.')
        except BaseException:self.Close();raise
    def devices(self):
        self.check(self.LockDeviceApi(),'blokada listy')
        try:
            items=(Device*16)();count=U();self.check(self.GetDevices(items,C.byref(count),16),'lista urządzeń')
            if count.value>16:raise RuntimeError('SDRplay: nieprawidłowa liczba urządzeń.')
            return [Device.from_buffer_copy(items[i]) for i in range(count.value)]
        finally:self.check(self.UnlockDeviceApi(),'zwolnienie listy')

def enumerate_devices(api=None):
    api=api or Api();api.open()
    try:return [dict(serial=d.serial.decode(errors='replace'),model=MODELS.get(d.hw,'nieznany'),available=bool(d.valid),index=i) for i,d in enumerate(api.devices())]
    finally:api.check(api.Close(),'zamknięcie API')

def configure(params,device,cfg):
    rate=int(cfg['rate']);rf=float(cfg['frequency']);ppm=float(cfg.get('ppm',0))
    if not math.isfinite(rf) or not 1000<=rf<=2000000000 or not math.isfinite(ppm) or abs(ppm)>200:raise ValueError('SDRplay: RF 1 kHz–2 GHz, PPM −200…200.')
    plans={240000:(3840000,16,300),250000:(2000000,8,300),500000:(2000000,4,600),960000:(3840000,4,600),1000000:(2000000,2,1536),2000000:(2000000,1,1536)}
    if rate not in plans:raise ValueError('SDRplay: obsługiwane próbkowanie I/Q 240k, 250k, 500k, 960k, 1M lub 2M próbek/s.')
    hardware,factor,bw=plans[rate];dev=params.device.contents;rx=params.a.contents
    dev.ppm=ppm;dev.fs.hz=hardware
    rx.tuner.rf.hz=rf;rx.tuner.if_type=0;rx.tuner.lo=1;rx.tuner.bw=bw
    reduction=int(cfg.get('rsp_gr',50));lna=int(cfg.get('rsp_lna',0))
    if not 20<=reduction<=59 or not 0<=lna<=27:raise ValueError('SDRplay: redukcja IF 20–59 dB, stan LNA 0–27 (zakres zależy od modelu/pasma).')
    rx.tuner.gain.gr=reduction;rx.tuner.gain.minimum=20;rx.tuner.gain.lna=lna
    rx.control.dc.dc=1;rx.control.dc.iq=1
    rx.control.decimation.enabled=int(factor>1);rx.control.decimation.factor=factor;rx.control.decimation.wide=1
    rx.control.agc.enabled=3 if cfg.get('rsp_agc',True) else 0;rx.control.agc.setpoint=-30
    rx.control.adsb=0
    antenna=cfg.get('rsp_antenna','A');bias=bool(cfg.get('biastee',False));reason=ext=0
    if device.hw in (255,6):
        if antenna!='A':raise ValueError('RSP1A/RSP1B: wybierz antenę A (jedno wejście).')
        rx.rsp1a.bias=bias;reason=0x10
    elif device.hw==2:
        if antenna not in ('A','B','Hi-Z'):raise ValueError('RSP2: wybierz A, B lub Hi-Z.')
        if bias and antenna!='B':raise ValueError('RSP2: Bias-Tee wymaga anteny B.')
        rx.rsp2.am_port=int(antenna=='Hi-Z');rx.rsp2.antenna=6 if antenna=='B' else 5;rx.rsp2.bias=bias;reason=0x80
    elif device.hw==3:
        if antenna not in ('A','Hi-Z'):raise ValueError('RSPduo: ta wersja używa pojedynczego tunera A; antena A lub Hi-Z.')
        if bias:raise ValueError('RSPduo: Bias-Tee jest na tunerze B; w tym trybie musi być wyłączone.')
        rx.duo.am_port=int(antenna=='Hi-Z');rx.duo.bias=0;reason=0x08000000
    elif device.hw in (4,7):
        if antenna not in ('A','B','C'):raise ValueError('RSPdx: wybierz A, B lub C.')
        if bias and antenna!='B':raise ValueError('RSPdx: Bias-Tee wymaga anteny B.')
        dev.dx.hdr=0;dev.dx.antenna='ABC'.index(antenna);dev.dx.bias=bias;ext=2
    elif device.hw==1:
        if bias or antenna!='A':raise ValueError('RSP1: jedno wejście antenowe; brak Bias-Tee.')
    else:raise ValueError('Nieobsługiwany model SDRplay.')
    return hardware,factor,reason,ext

def native_stream(cfg,stop,on_block,on_log,api=None):
    """Copy native buffers into a bounded queue; DSP runs outside API callbacks."""
    api=api or Api();api.open();selected=False;initialised=False;chosen=None;params=None
    buffers=queue.Queue(128);errors=queue.Queue();last=[time.monotonic()];expected=[None];last_overload=[0.]
    def fail(text):
        try:errors.put_nowait(RuntimeError(text))
        except queue.Full:pass
    @STREAM
    def samples(xi,xq,info,count,reset,context):
        if stop.is_set() or not count:return
        try:
            if reset:expected[0]=None
            if not info:raise RuntimeError('SDRplay: brak metadanych bufora.')
            first=info.contents.first
            if expected[0] is not None and first!=expected[0]:raise RuntimeError('Przerwa w strumieniu próbek SDRplay; uruchom odbiór ponownie.')
            expected[0]=(first+count)&0xffffffff
            if not 0<count<=4000000 or not xi or not xq:raise RuntimeError('Nieprawidłowy bufor próbek SDRplay.')
            z=np.ctypeslib.as_array(xi,shape=(count,)).astype(np.float32)/32768
            z=z.astype(np.complex64);z.imag=np.ctypeslib.as_array(xq,shape=(count,)).astype(np.float32)/32768
            buffers.put_nowait(z);last[0]=time.monotonic()
        except Exception as exc:fail(str(exc))
    @STREAM
    def unused(*args):pass
    @EVENT
    def event(kind,tuner,details,context):
        try:
            if kind in (2,4):fail('SDRplay odłączony lub awaria urządzenia.')
            elif kind==1:
                api.check(api.Update(chosen.handle,tuner,0x04000000,0),'potwierdzenie przeciążenia')
                if time.monotonic()-last_overload[0]>1:
                    last_overload[0]=time.monotonic();on_log('SDRplay: zmiana przeciążenia wejścia; sprawdź LNA i redukcję IF.\n')
        except Exception as exc:fail(str(exc))
    callbacks=Callbacks(samples,unused,event)
    try:
        devices=api.devices();serial=str(cfg.get('rsp_serial','')).strip();index=int(cfg.get('index',cfg.get('rtl_index',0)))
        if serial:chosen=next((d for d in devices if d.serial.decode(errors='replace')==serial),None)
        elif 0<=index<len(devices):chosen=devices[index]
        if chosen is None:raise RuntimeError('Nie znaleziono wybranego SDRplay. Podłącz RSP i użyj Wykryj SDRplay.')
        if not chosen.valid:raise RuntimeError('Wybrany SDRplay jest zajęty lub niegotowy.')
        if chosen.hw==3:
            if not chosen.duo_mode&1 or not chosen.tuner&1:raise RuntimeError('RSPduo: wymagany wolny pojedynczy tuner A.')
            chosen.duo_mode=1;chosen.tuner=1
        else:chosen.tuner=1
        api.check(api.LockDeviceApi(),'blokada wyboru')
        try:api.check(api.SelectDevice(C.byref(chosen)),'wybór urządzenia');selected=True
        finally:api.check(api.UnlockDeviceApi(),'zwolnienie wyboru')
        params=C.POINTER(Params)();api.check(api.GetDeviceParams(chosen.handle,C.byref(params)),'parametry')
        if not params or not params.contents.device or not params.contents.a:raise RuntimeError('SDRplay: brak parametrów tunera A.')
        hardware,factor,reason,ext=configure(params.contents,chosen,cfg)
        on_log(f'SDRplay {MODELS.get(chosen.hw)} · {cfg["frequency"]} Hz · ADC {hardware} Hz / {factor} = I/Q {cfg["rate"]} Hz · AGC {bool(cfg.get("rsp_agc",True))}\n')
        api.check(api.Init(chosen.handle,C.byref(callbacks),None),'start strumienia');initialised=True
        last[0]=time.monotonic()
        while not stop.is_set():
            if not errors.empty():raise errors.get_nowait()
            try:z=buffers.get(timeout=.1)
            except queue.Empty:
                if time.monotonic()-last[0]>5:raise RuntimeError('SDRplay: brak próbek przez 5 s. Sprawdź USB i usługę API.')
                continue
            on_block(z)
    finally:
        if initialised:
            if cfg.get('biastee'):
                if chosen.hw in (255,6):params.contents.a.contents.rsp1a.bias=0
                elif chosen.hw==2:params.contents.a.contents.rsp2.bias=0
                elif chosen.hw in (4,7):params.contents.device.contents.dx.bias=0
                try:api.check(api.Update(chosen.handle,chosen.tuner,reason,ext),'Bias-Tee OFF')
                except Exception as exc:on_log(str(exc)+'\n')
            try:api.check(api.Uninit(chosen.handle),'zatrzymanie strumienia')
            except Exception as exc:
                # Keep callable objects alive until helper exit if vendor teardown failed.
                globals().setdefault('_retained_callbacks',[]).append(callbacks);on_log(str(exc)+'\n')
        if selected:
            locked=False
            try:
                api.check(api.LockDeviceApi(),'blokada zwolnienia');locked=True
                api.check(api.ReleaseDevice(C.byref(chosen)),'zwolnienie RSP')
            except Exception as exc:on_log(str(exc)+'\n')
            finally:
                if locked:api.UnlockDeviceApi()
        api.Close()
