"""Keep the narrow RF window steady while the decoder marker tunes inside it."""
import numpy as np
def fragment(samples,cfg,iq,centered=False):
    offset=float(cfg['offset']) if iq else 0
    if not iq:return samples,0
    mode=cfg.get('mode','CW')
    if mode=='WSPR':low,high=offset+1390,offset+1610
    elif mode in ('FT8','FT4','JS8'):low,high=offset,offset+3000
    elif mode=='PSK31':low,high=offset+cfg.get('tone',1000)-100,offset+cfg.get('tone',1000)+100
    elif mode=='Olivia':
        from olivia import parameters
        _,bandwidth,tone=parameters(cfg)
        low,high=offset+tone-bandwidth/2,offset+tone+bandwidth/2
    elif mode=='MFSK16':
        from mfsk16 import BANDWIDTH, DEFAULT_TONE
        tone=cfg.get('tone',DEFAULT_TONE)
        low,high=offset+tone-BANDWIDTH/2,offset+tone+BANDWIDTH/2
    elif mode=='RTTY':low,high=offset+cfg.get('mark',2125)-100,offset+cfg.get('mark',2125)+cfg.get('shift',170)+100
    else:low,high=offset-100,offset+100
    if centered and mode not in ('FT8','FT4','JS8','WSPR'):
        center=(low+high)/2 if mode in ('PSK31','Olivia','MFSK16') else offset+(cfg.get('mark',2125) if mode=='RTTY' else 0)
    else:
        center=0 if low>=-3500 and high<=3500 else round((low+high)/8000)*4000
    if not center:return samples,0
    return samples*np.exp(-2j*np.pi*center*np.arange(len(samples))/cfg['rate']),center
