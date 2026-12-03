"""Offline WAV verification using the same decoder classes as the GUI."""
import wave,threading
import numpy as np
from cw import Decoder as CW
from rtty import Decoder as RTTY,Audio
from ft8_mode import Decoder as SlotDecoder

def decode_wav(path,cfg):
    if cfg['mode']=='Olivia':
        from olivia import Decoder, audio_frontend
        return decode_streaming_text(path,cfg,Decoder,audio_frontend)
    if cfg['mode']=='MFSK16':
        from mfsk16 import Decoder, audio_frontend
        return decode_streaming_text(path,cfg,Decoder,audio_frontend)
    if cfg['mode']=='PSK31':
        from psk31 import Audio as MonoAudio, Decoder
        def frontend(settings, iq):
            return Audio(settings['rate'],8000,True,settings['offset']) if iq else MonoAudio(settings['rate'])
        return decode_streaming_text(path,cfg,lambda settings:Decoder(settings.get('tone',1000)),frontend)
    mode=cfg['mode'];timed=mode in ('FT8','FT4','WSPR','JS8');iq=cfg.get('iq',False);texts=[];status=[];stop=threading.Event()
    with wave.open(str(path),'rb') as w:
        if w.getsampwidth()!=2 or w.getcomptype()!='NONE' or w.getnchannels() not in (1,2):raise ValueError('Wymagany WAV PCM16 mono/stereo.')
        if iq and w.getnchannels()!=2:raise ValueError('I/Q wymaga WAV stereo.')
        rate=w.getframerate();offset=cfg.get('offset',0);frontend=None
        if mode=='CW':decoder=CW(rate,cfg.get('tone',700),cfg.get('wpm',20),cfg.get('auto',True),iq,offset)
        elif mode=='WSPR':
            from wspr import Decoder as WSPR
            frontend=Audio(rate,12000,iq,offset)
            decoder=WSPR(texts.append,status.append,stop,dial_hz=cfg.get('frequency',0)+(offset if iq else 0))
        elif mode=='JS8':
            from js8_mode import Decoder as JS8
            frontend=Audio(rate,12000,iq,offset)
            decoder=JS8(texts.append,status.append,stop)
        elif timed or mode=='RTTY':
            frontend=Audio(rate,12000 if timed else 8000,iq,offset)
            decoder=SlotDecoder(texts.append,status.append,stop,mode=mode) if timed else RTTY(mark=cfg.get('mark',2125),shift=cfg.get('shift',170),baud=cfg.get('baud',45.45),reverse=cfg.get('reverse',False))
        else:raise ValueError('Tryby: CW, RTTY, FT8, FT4, JS8, WSPR.')
        while True:
            raw=w.readframes(max(1,rate//10))
            if not raw:break
            a=np.frombuffer(raw,dtype='<i2').reshape(-1,w.getnchannels())/32768
            z=a[:,0]+1j*a[:,1] if iq else a[:,0]
            decoder.feed(frontend.feed(z) if frontend else z)
        if timed:decoder.finish();text=''.join(texts)
        else:text=decoder.finish()
        return {'mode':mode,'rate':rate,'iq':iq,'text':text,'status':status}


def decode_streaming_text(path, cfg, decoder_type, audio_frontend):
    iq = cfg.get('iq', False)
    with wave.open(str(path), 'rb') as recording:
        channels = recording.getnchannels()
        if recording.getsampwidth() != 2 or recording.getcomptype() != 'NONE' or channels not in (1, 2):
            raise ValueError('Wymagany WAV PCM16 mono/stereo.')
        if iq and channels != 2:
            raise ValueError('I/Q wymaga WAV stereo.')
        rate = recording.getframerate()
        settings = dict(cfg, rate=rate, offset=cfg.get('offset', 0))
        frontend = audio_frontend(settings, iq)
        decoder = decoder_type(settings)
        text = []
        try:
            while raw := recording.readframes(rate // 10):
                samples = np.frombuffer(raw, dtype='<i2').reshape(-1, channels) / 32768
                signal = samples[:, 0] + 1j * samples[:, 1] if iq else samples[:, 0]
                text.append(decoder.feed(frontend.feed(signal)))
            text.append(decoder.finish())
        finally:
            if hasattr(decoder, 'close'):
                decoder.close()
    return {'mode': cfg['mode'], 'rate': rate, 'iq': iq, 'text': ''.join(text), 'status': []}
