"""Keep the Windows RTL-SDR device open across scanner tuning steps."""
import ctypes as ct
import os
import threading
import time
from contextlib import contextmanager

from rtl_input import executable, raw_iq


_IQ_CALLBACK = ct.CFUNCTYPE(None, ct.c_void_p, ct.c_uint32, ct.c_void_p)


class ScannerStream:
    def __init__(self, dll):
        self.dll = dll
        self.device = ct.c_void_p()
        self.biastee = False
        signatures = {
            'open': (ct.POINTER(ct.c_void_p), ct.c_uint32),
            'close': (ct.c_void_p,),
            'set_sample_rate': (ct.c_void_p, ct.c_uint32),
            'set_center_freq': (ct.c_void_p, ct.c_uint32),
            'set_freq_correction': (ct.c_void_p, ct.c_int),
            'set_tuner_gain_mode': (ct.c_void_p, ct.c_int),
            'get_tuner_gains': (ct.c_void_p, ct.POINTER(ct.c_int)),
            'set_tuner_gain': (ct.c_void_p, ct.c_int),
            'set_bias_tee': (ct.c_void_p, ct.c_int),
            'reset_buffer': (ct.c_void_p,),
            'read_async': (ct.c_void_p, _IQ_CALLBACK, ct.c_void_p, ct.c_uint32, ct.c_uint32),
            'cancel_async': (ct.c_void_p,),
        }
        for name, args in signatures.items():
            method = getattr(dll, 'rtlsdr_' + name)
            method.argtypes = args
            method.restype = ct.c_int

    def set(self, name, value, label):
        code = getattr(self.dll, 'rtlsdr_' + name)(self.device, value)
        if code:
            raise RuntimeError(f'RTL-SDR: {label}, kod {code}.')

    def open(self, cfg, log):
        code = self.dll.rtlsdr_open(ct.byref(self.device), cfg['index'])
        if code:
            raise RuntimeError(f'Nie udało się otworzyć RTL-SDR, kod {code}. Sprawdź WinUSB i czy odbiornik jest wolny.')
        self.set('set_sample_rate', cfg['rate'], 'ustawienie próbkowania')
        if cfg['ppm']:
            self.set('set_freq_correction', int(cfg['ppm']), 'ustawienie korekcji PPM')
        self.biastee = cfg.get('biastee', False)
        self.set('set_bias_tee', int(self.biastee), 'ustawienie Bias-Tee')
        self.set('set_tuner_gain_mode', int(cfg['gain'] != 0), 'ustawienie trybu wzmocnienia')
        if cfg['gain']:
            count = self.dll.rtlsdr_get_tuner_gains(self.device, None)
            if count <= 0:
                raise RuntimeError('RTL-SDR: brak tabeli wzmocnienia tunera.')
            gains = (ct.c_int * count)()
            if self.dll.rtlsdr_get_tuner_gains(self.device, gains) != count:
                raise RuntimeError('RTL-SDR: nie udało się odczytać tabeli wzmocnienia.')
            gain = min(gains, key=lambda value: abs(value-cfg['gain']*10))
            self.set('set_tuner_gain', gain, 'ustawienie wzmocnienia')
        log('RTL: otwarto jedno połączenie USB dla skanera.')

    def __call__(self, cfg, stop, on_block, log):
        if stop.is_set():
            return
        if not self.device:
            self.open(cfg, log)
        self.set('set_center_freq', cfg['frequency'], 'przestrojenie tunera')
        if self.dll.rtlsdr_reset_buffer(self.device):
            raise RuntimeError('RTL-SDR: nie udało się wyczyścić bufora USB.')
        finished = threading.Event()
        errors = []
        last_sample = time.monotonic()

        @_IQ_CALLBACK
        def block(pointer, length, context):
            nonlocal last_sample
            if not stop.is_set() and not errors:
                try:
                    last_sample = time.monotonic()
                    on_block(raw_iq(ct.string_at(pointer, length)))
                except Exception as error:
                    errors.append(error)
            if stop.is_set() or errors:
                self.dll.rtlsdr_cancel_async(self.device)

        def watch():
            while not finished.wait(.05):
                if not stop.is_set() and time.monotonic()-last_sample > 5 and not errors:
                    errors.append(RuntimeError('RTL-SDR nie dostarcza próbek przez 5 s.'))
                if stop.is_set() or errors:
                    self.dll.rtlsdr_cancel_async(self.device)

        watchdog = threading.Thread(target=watch, daemon=True)
        watchdog.start()
        try:
            code = self.dll.rtlsdr_read_async(self.device, block, None, 8, 65536)
        finally:
            finished.set()
            watchdog.join()
        if errors:
            raise errors[0]
        if not stop.is_set():
            raise RuntimeError(f'RTL-SDR przerwał odczyt, kod {code}.')

    def close(self):
        if self.device:
            try:
                if self.biastee:
                    self.set('set_bias_tee', 0, 'wyłączenie Bias-Tee')
            finally:
                self.dll.rtlsdr_close(self.device)
                self.device = ct.c_void_p()


@contextmanager
def scanner_stream(source):
    """Use the bundled DLL on Windows and retain the existing stream elsewhere."""
    from aviation_ui import rtl_stream
    if os.name != 'nt' or not source.startswith('RTL') or os.environ.get('RADIOMESH_RTL_SDR'):
        yield rtl_stream
        return
    path = executable().with_name('rtlsdr.dll')
    try:
        with os.add_dll_directory(str(path.parent)):
            stream = ScannerStream(ct.CDLL(str(path)))
    except (OSError, AttributeError):
        yield rtl_stream
        return
    try:
        yield stream
    finally:
        stream.close()
