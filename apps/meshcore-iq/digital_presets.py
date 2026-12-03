"""Receive presets: FT8 dial frequencies; CW/RTTY are starting examples."""
BANDS={
 '160 m':(1830000,1850000,1840000),
 '80 m':(3530000,3580000,3573000),
 '40 m':(7030000,7040000,7074000),
 '30 m':(10120000,10140000,10136000),
 '20 m':(14030000,14080000,14074000),
 '17 m':(18080000,18102000,18100000),
 '15 m':(21030000,21080000,21074000),
 '12 m':(24900000,24920000,24915000),
 '10 m':(28030000,28080000,28074000),
}
FT8_SOURCE='https://www.eurao.org/ca/node/913'
FT4_SOURCE='https://github.com/WSJTX/wsjtx/blob/master/models/FrequencyList.cpp'
FT4_BANDS={'80 m':3575000,'60 m':5357000,'40 m':7047500,'30 m':10140000,
           '20 m':14080000,'17 m':18104000,'15 m':21140000,'12 m':24919000,
           '10 m':28180000,'6 m':50318000,'2 m':144170000}
WSPR_BANDS={'160 m':1836600,'80 m':3568600,'40 m':7038600,'30 m':10138700,
            '20 m':14095600,'17 m':18104600,'15 m':21094600,'12 m':24924600,
            '10 m':28124600,'2 m':144489000,'70 cm':432300000}
JS8_BANDS={'160 m':1842000,'80 m':3578000,'40 m':7078000,'30 m':10130000,
           '20 m':14078000,'17 m':18104000,'15 m':21078000,'12 m':24922000,
           '10 m':28078000,'6 m':50318000,'2 m':144178000}
JS8_SOURCE='https://github.com/js8call/js8call/blob/main/FrequencyList.cpp'
OLIVIA_BANDS={'40 m':7071000,'20 m':14071000}
OLIVIA_SOURCE='https://oliviadigitalmode.org/'
# W1AW reference RF frequencies, with the receiver dial shifted down by the audio center.
MFSK16_BANDS={'80 m':3596000,'40 m':7093500,'20 m':14093500,'17 m':18101000,
              '15 m':21093500,'10 m':28093500}
PSK31_BANDS={'160 m':1838000,'80 m':3580000,'40 m':7070000,'30 m':10142000,'20 m':14070000,
            '17 m':18100000,'15 m':21080000,'12 m':24920000,'10 m':28120000}
PSK31_SOURCE='https://www.arrl.org/news/eurao-announces-give-psk31-a-try-qso-party'

def bands_for_mode(mode):
    return {'FT4':FT4_BANDS,'WSPR':WSPR_BANDS,'JS8':JS8_BANDS,'Olivia':OLIVIA_BANDS,'MFSK16':MFSK16_BANDS}.get(mode,BANDS)

def preset(band,mode):
    index=0 if mode.startswith('CW') else 1 if mode=='RTTY' else 2
    psk=mode=='PSK31'
    if mode in ('FT4','WSPR','JS8','Olivia','MFSK16'):
        frequency=bands_for_mode(mode)[band]
    else:
        frequency=PSK31_BANDS[band] if psk else BANDS[band][index]
    return {'frequency':frequency,'tone':1500 if mode in ('Olivia','MFSK16') else 1000 if psk else 700,'offset':700 if index==0 else 0,'wpm':20,'mark':2125,'shift':170,'baud':45.45,'rate':48000}
def hint(source,mode,frequency,tone=700,rate=48000,mark=2125,shift=170):
    if mode=='MFSK16':
        return f'MFSK16 · USB {frequency/1e6:.6f} MHz · środek audio {tone:g} Hz. Kliknij środek śladu, aby dostroić tekst.'
    if mode=='Olivia':
        return f'Olivia · USB {frequency/1e6:.6f} MHz · środek audio {tone:g} Hz. Wybierz format nadajnika i kliknij środek sygnału na widmie.'
    if mode=='JS8':
        return f'JS8 Normal · USB {frequency/1e6:.6f} MHz · audio 200–3000 Hz · okres 15 s. Zsynchronizuj zegar UTC.'
    if mode=='WSPR':
        return f'WSPR · USB {frequency/1e6:.6f} MHz · audio około 1500 Hz · okres 2 min. Zsynchronizuj zegar UTC.'
    if mode=='FT4':
        tuner='Tuner USB stroi automatycznie.' if source.startswith(('RTL','SDRplay')) else 'Ustaw tę częstotliwość ręcznie na odbiorniku.'
        return f'FT4 · USB {frequency/1e6:.6f} MHz · dekodowanie 200–3000 Hz · okres 7,5 s. {tuner} Zsynchronizuj zegar UTC.'
    if mode=='PSK31':
        tuner='Tuner USB stroi automatycznie.' if source.startswith(('RTL','SDRplay')) else 'Na odbiorniku ustaw tę częstotliwość ręcznie w USB.'
        return f'PSK31 (BPSK) · USB {frequency/1e6:.6f} MHz · ton {tone:g} Hz. {tuner} Kliknij ślad sygnału na widmie, aby dostroić dekoder.'
    if source.startswith('SDRplay'):return f'SDRplay USB: Start ustawi {frequency/1000000:.6f} MHz przez API 3.15. I/Q {rate/1000:g} kS/s; wybierz antenę i AGC. Pole MHz i ± przestrajają podczas odbioru; pozostałe parametry zmieniaj po Stop.'
    mhz=frequency/1e6
    if source.startswith('RTL'):return f'RTL V4: Start dostroi tuner do {mhz:.6f} MHz. Pole MHz i ± przestrajają podczas odbioru; preset pasma stosuj po Stop. CW/RTTY: częstotliwości startowe, dostrój do stacji; FT8: częstotliwość USB.'
    if source in ('Stereo I/Q','Malahit / stereo I/Q'):return f'Na odbiorniku ustaw {mhz:.6f} MHz i wyjście stereo I/Q (Malahit: IQ, nie RX). I=lewy, Q=prawy; wybierz obsługiwane próbkowanie. Offset CW wskazuje ton; RTTY/FT8 podstawę pasma. Radio przestrój ręcznie.'
    common=f'Malahit: ustaw ręcznie {mhz:.6f} MHz; wybierz audio RX przez USB (nie IQ), wejście Malahit RX i {rate:g} Hz w programie. '
    if mode.startswith('CW'):return common+f'Tryb CW (jeśli dostępny) lub USB; dostrój stację do tonu {tone:g} Hz. Filtr około 500–1000 Hz, obejmujący ton. To punkt startowy, nie stała częstotliwość CW.'
    if mode=='RTTY':return common+f'Tryb USB, filtr obejmujący oba tony (domyślnie około 2,8–3 kHz). Dostrój sygnał do mark {mark:g} Hz i space {mark+shift:g} Hz; odwrotne tony: Odwróć mark/space. Częstotliwość jest przykładem do szukania stacji.'
    return common+'Tryb USB także na 80/40 m; filtr około 3 kHz, obejmujący audio 0–3000 Hz. Nie używaj wąskiego filtra CW. Bez przesterowania audio; zegar komputera zsynchronizowany. Program nie przestraja Malahita.'
