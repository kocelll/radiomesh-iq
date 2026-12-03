"""Receive suggestions from frequency conventions, never signal classification."""
from digital_presets import BANDS,FT4_BANDS,JS8_BANDS,WSPR_BANDS
from hf_scan import RANGES

MODES=('Auto','AM','USB','LSB','CW','RTTY','FT8','FT4','JS8','WSPR','PSK31','Olivia','MFSK16','NFM','WFM')
PASSBANDS={'USB':(150,3000),'LSB':(-3000,-150),'CW':(-300,300),
           'RTTY':(100,3500),'FT8':(0,3500),'FT4':(0,3500),'PSK31':(150,3000),'AM':(-5000,5000),'NFM':(-6500,6500),
           'WFM':(-80000,80000),'WSPR':(1390,1610),'JS8':(200,3000),'Olivia':(500,2500),'MFSK16':(1250,1750)}

def passband(mode,bandwidth=None):
    low,high=PASSBANDS[mode]
    scale=bandwidth/(high-low) if bandwidth is not None else 1
    return low*scale,high*scale

FILTER_PRESETS=('Domyślny','Wąski','Normalny','Szeroki')
FILTER_WIDTHS={'AM':(4000,6000,10000),'NFM':(8000,12500,16000),'WFM':(120000,160000,170000),
               'USB':(1800,2700,3300),'LSB':(1800,2700,3300),'CW':(250,600,1000)}

def filter_limits(mode):
    if mode=='WFM':
        return 120000,170000
    if mode=='CW':
        return 200,1200
    return 500,16000

def parse_filter_width(value,mode):
    import re
    from decimal import Decimal

    match=re.fullmatch(r'([0-9]+(?:[.,][0-9]+)?)\s*(khz|hz)?',value.strip(),re.IGNORECASE)
    if not match:
        raise ValueError('Wpisz szerokość w Hz lub kHz, np. 9500 Hz albo 9,5 kHz.')
    width=Decimal(match[1].replace(',','.'))
    if (match[2] or '').lower()=='khz':
        width*=1000
    low,high=filter_limits(mode)
    if not low<=width<=high:
        raise ValueError(f'Filtr {mode}: wpisz szerokość od {low} do {high} Hz.')
    return round(width)

def listen_bandwidth(mode,dial,favorite,adjustment,preset='Domyślny'):
    if adjustment and adjustment[0]==mode:return adjustment[1]
    if mode in FILTER_WIDTHS and preset in FILTER_PRESETS[1:]:
        return FILTER_WIDTHS[mode][FILTER_PRESETS.index(preset)-1]
    if favorite and (dial,mode)==(favorite.get('dial_hz',favorite['frequency']),favorite['mode']):
        return favorite.get('bandwidth',favorite.get('filter_hz'))
    if mode=='AM' and 118000000<=dial<137000000:return 6000
    return None
CW_RANGES=((1810000,1838000),(3500000,3570000),(7000000,7040000),(10100000,10130000),
           (14000000,14070000),(18068000,18095000),(21000000,21070000),(24890000,24915000),(28000000,28070000))
SOURCES=('https://www.iaru-r1.org/wp-content/uploads/2019/08/hf_r1_bandplan.pdf',
         'https://www.arrl.org/files/file/OTA%20Magazine/OTA%20FT8.pdf')

def suggestion(frequency):
    f=float(frequency)
    for dial in WSPR_BANDS.values():
        if f==dial or dial+1390<=f<=dial+1610:
            return 'WSPR',float(dial),'okolica częstotliwości WSPR / USB'
    for dial in FT4_BANDS.values():
        # 60 m is a few shared channels (voice USB, FT8, FT4): don't claim FT4 there.
        if 5351500<=dial<=5366500:continue
        if dial<=f<dial+3000:return 'FT4',float(dial),'okolica częstotliwości FT4 / USB'
    if 87500000<=f<108000000:return 'WFM',f,'radiofonia UKF FM'
    if 118000000<=f<137000000 or 225000000<=f<400000000:
        return 'AM',f,'lotnicze AM; sugestia z zakresu, nie rozpoznanie emisji'
    if 400150000<=f<=406000000:
        return 'NFM',f,'pasmo radiosond meteorologicznych; odsłuch sygnału'
    if 144000000<=f<146000000:
        return 'NFM',f,'VHF 2 m; punkt startowy NFM, inny tryb wybierz ręcznie'
    if 430000000<=f<440000000 or 446000000<=f<446200000:
        return 'NFM',f,'UHF / PMR446; punkt startowy analogowego NFM, bez dekodowania emisji cyfrowych'
    for band,(_,_,dial) in BANDS.items():
        if dial<=f<dial+3000:return 'FT8',float(dial),'okolica częstotliwości FT8 / USB'
    if any(a<=f<b for a,b in CW_RANGES):return 'CW',f,'fragment zwykle używany do CW'
    if 29100000<=f<=29700000:return 'NFM',f,'górna część 10 m — sugestia NFM'
    if 5351500<=f<=5366500:return 'USB',f,'wyjątek 60 m — USB'
    if any(a<=f<=b for name,(a,b) in RANGES.items() if b<=30000000 and name.startswith('Radio')):return 'AM',f,'pasmo radiofonii KF – AM'
    if any(a<=f<=b for name,(a,b) in RANGES.items() if b<=30000000 and not name.startswith('Radio')):return ('LSB' if f<10000000 else 'USB'),f,'zwyczaj użycia wstęgi SSB'
    return 'AM',f,'domyślny AM poza zdefiniowanymi zakresami amatorskimi'

def resolve(selection,frequency,peak=False):
    mode,dial,why=suggestion(frequency)
    if selection=='Auto':return mode,dial,why+'; sugestia z częstotliwości'
    if selection not in MODES:raise ValueError('Nieznany tryb odbioru')
    # A detected tone is above the USB dial frequency.
    if not (selection in ('FT8','FT4','WSPR') and mode==selection and peak):
        dial=float(frequency)
        if selection in ('WSPR','Olivia','MFSK16') and peak:dial-=1500
        if selection=='JS8' and peak:
            dial=next((preset for preset in JS8_BANDS.values() if preset<=frequency<preset+3000),dial-1500)
    if selection=='PSK31' and peak:dial-=1000
    return selection,dial,'wybór ręczny'

def decoder_settings(mode,dial,center=None):
    if mode not in ('CW','RTTY','FT8','FT4','JS8','WSPR','PSK31','Olivia','MFSK16'):raise ValueError('Dekodery: CW, RTTY, FT8, FT4, JS8, WSPR, PSK31, Olivia lub MFSK16')
    frequency=round(center if center is not None else (dial-700 if mode=='CW' else dial))
    return dict(mode='CW / Morse' if mode=='CW' else mode,frequency=frequency,tone=1500 if mode in ('Olivia','MFSK16') else 1000 if mode=='PSK31' else 700,
                offset=round(dial-frequency),mark=2125,shift=170,baud=45.45,rate=240000)
