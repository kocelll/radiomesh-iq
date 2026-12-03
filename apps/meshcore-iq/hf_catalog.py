"""Receive-only stations, scheduled broadcasts and activity centres.

Activity centres are not fixed stations. Receiver filter settings are our
listening presets, not transmitted bandwidths or a legal transmission plan.
"""
from digital_presets import FT4_BANDS, FT4_SOURCE, JS8_BANDS, JS8_SOURCE, MFSK16_BANDS, OLIVIA_BANDS, OLIVIA_SOURCE, PSK31_BANDS, PSK31_SOURCE, WSPR_BANDS

from listening_catalog import SOURCES as LISTENING_SOURCES, populate
import extra_channels

SOURCES={
    **LISTENING_SOURCES,
    **extra_channels.SOURCES,
    'ARRL FT8':'https://www.arrl.org/files/file/OTA%20Magazine/OTA%20FT8.pdf',
    'IARU R1':'https://www.iaru-r1.org/wp-content/uploads/2019/08/hf_r1_bandplan.pdf',
    'NCDXF/IARU':'https://www.ncdxf.org/beacon/index.html',
    'NIST WWV':'https://www.nist.gov/pml/time-and-frequency-division/time-distribution/radio-station-wwv/nist-radio-broadcasts-frequently',
    'ICAO EUR':'https://www.icao.int/EURNAT/EUR%20and%20NAT%20Documents/EUR%20Documents/EUR%20Documents/011%20-%20EUR%20Frequency%20Management%20Manual/EUR%20Doc%20011.pdf',
    'CEPT PMR446':'https://docdb.cept.org/download/1491',
    'ARRL W1AW':'https://www.arrl.org/w1aw-operating-schedule',
    'DWD':'https://www.dwd.de/EN/specialusers/shipping/broadcast_en/broadcast_rtty_1_092023.pdf?__blob=publicationFile&v=2',
    'RRI B26':'https://www.rri.ro/en/useful-information-en/how-to-listen/rri-2026-2027-winter-broadcast-frequencies-and-alternative-frequencies-id1073489.html',
    'Radio Carpathia':'https://radiocarpathia.org/about-radio-carpathia/',
    'Polskie Radio':'https://www2.polskieradio.pl/czestotliwosci/drukuj.aspx?program=1',
    'IARU VHF/UHF':'https://www.iaru-r1.org/wp-content/uploads/2024/11/VHF_Handbook_V10_02.pdf',
    'FT8 Activity':'https://ft8activity-na.net/rules/',
    'WSJT-X':FT4_SOURCE,
    'JS8Call':JS8_SOURCE,
    'PSK31':PSK31_SOURCE,
    'Olivia Digital DXers':OLIVIA_SOURCE,
}
GROUPS=('Wszystkie','Radio AM','Radio UKF','FT8','FT4','JS8','WSPR','RTTY','PSK31','Olivia','MFSK16','CW','CW QRP','SSB QRP','Radiolatarnie','Stacje czasu','FM','Przemienniki 2 m','Przemienniki 70 cm','Przemienniki inne','Aircraft','Ratownictwo','Morskie VHF','Kolej','PMR446','CB','Satelity','Faks pogodowy','SSTV')
ROWS=[]
def add(frequencies,group,name,mode,settings,kind,source,**parameters):
    for frequency in frequencies:
        ROWS.append(dict(frequency=frequency,group=group,name=name,mode=mode,
                         settings=settings,kind=kind,source=source,
                         **{'url':SOURCES[source],**parameters}))

for band,frequency in OLIVIA_BANDS.items():
    add((frequency,),'Olivia',f'Olivia 8/250 · {band}','Olivia','USB · środek audio 1500 Hz',
        'Częstotliwość nastawy USB dla centrum aktywności.','Olivia Digital DXers',
        step='10 Hz',tone=1500,olivia_mode='8/250')
for band,dial in MFSK16_BANDS.items():
    add((dial+1500,),'MFSK16',f'W1AW · MFSK16 · {band}','MFSK16','USB · środek audio 1500 Hz',
        'Częstotliwość startowa na biuletyn cyfrowy. Sprawdź rozkład i dostrój do środka sygnału.',
        'ARRL W1AW',dial_hz=dial,step='10 Hz',tone=1500)
for band,frequency in PSK31_BANDS.items():
    add((frequency,),'PSK31',f'PSK31 · {band}','PSK31','USB · ton początkowy 1000 Hz',
        'Punkt wyjścia do odbioru. Kliknij na widmie konkretny ślad BPSK31; stacje zajmują różne tony audio.',
        'PSK31',step='10 Hz',tone=1000)
add((1840000,3573000,7074000,10136000,14074000,18100000,21074000,24915000,28074000),
    'FT8','FT8','FT8','USB; audio 0–3,5 kHz; zsynchronizuj zegar UTC',
    'Częstotliwość nastawy USB; sygnały powyżej niej, zwykle w paśmie 3 kHz.','ARRL FT8',step='100 Hz')
add((144174000,432174000),'FT8','FT8 · VHF/UHF','FT8','USB · zsynchronizuj zegar UTC',
    'Punkty aktywności FT8 na 2 m i 70 cm. Odbiór zależy od lokalnych stacji i propagacji.','FT8 Activity',step='100 Hz')
for band,frequency in FT4_BANDS.items():
    add((frequency,),'FT4',f'FT4 · {band}','FT4','USB · okres 7,5 s · zsynchronizuj zegar UTC',
        'Częstotliwość nastawy USB z listy WSJT-X. Sygnałów szukaj powyżej tej częstotliwości.','WSJT-X',step='100 Hz')
for band,frequency in WSPR_BANDS.items():
    add((frequency,),'WSPR',f'WSPR · {band}','WSPR','USB · około 1500 Hz audio · okres 2 min',
        'Częstotliwość nastawy USB z listy WSJT-X. Zsynchronizuj zegar UTC.','WSJT-X',step='10 Hz')
for band,frequency in JS8_BANDS.items():
    add((frequency,),'JS8',f'JS8 · {band}','JS8','USB · JS8 Normal · okres 15 s',
        'Częstotliwość nastawy USB z listy JS8Call. Zsynchronizuj zegar UTC.','JS8Call',step='10 Hz')
add((14230000,),'SSTV','SSTV · centrum aktywności 20 m','USB','USB · filtr audio 150–3000 Hz',
    'Odsłuch sygnału obrazu. Dekodowanie obrazu wymaga osobnego dekodera.','IARU R1',step='100 Hz')
add((1836000,3560000,7030000,10116000,14060000,18086000,21060000,24906000,28060000),
    'CW QRP','CW QRP','CW','Ton 700 Hz; filtr audio 400–1000 Hz',
    'Centrum aktywności telegraficznej małej mocy; nie stała stacja.','IARU R1')
add((3690000,7090000),'SSB QRP','SSB QRP','LSB','LSB; filtr audio 150–3000 Hz',
    'Centrum aktywności rozmów małą mocą; punkt wyjścia do strojenia.','IARU R1')
add((14285000,18130000,21285000,24950000,28360000),'SSB QRP','SSB QRP','USB','USB; filtr audio 150–3000 Hz',
    'Centrum aktywności rozmów małą mocą; punkt wyjścia do strojenia.','IARU R1')
add((14100000,18110000,21150000,24930000,28200000),'Radiolatarnie','NCDXF/IARU','CW',
    'Ton 700 Hz; filtr audio 400–1000 Hz; identyfikacja 22 WPM',
    'Radiolatarnie propagacyjne, kolejno co 10 s; cykl 3 min. Sprawdź bieżący harmonogram.','NCDXF/IARU')
add((2500000,5000000,10000000,15000000,20000000),'Stacje czasu','WWV (USA)','AM',
    'AM; filtr ±5 kHz; odsłuch głosu i znaczników czasu',
    'Stała stacja czasu; na 2,5 / 5 / 10 / 15 MHz także WWVH z Hawajów. Odbiór zależy od propagacji.','NIST WWV')
add((29600000,),'FM','FM wywoławcza','NFM','NFM; filtr ±6,5 kHz',
    'Częstotliwość wywoławcza FM, nie stała stacja.','IARU R1')
add((121500000,),'Aircraft','Lotnicza awaryjna','AM','AM; RF 121,500 MHz',
    'Międzynarodowa częstotliwość awaryjna. Punkt nasłuchu, bez gwarancji aktywności.','ICAO EUR',
    step='25 kHz',filter_hz=10000)
populate(add)
for frequency,name in ((4583000,'DDK 2'),(7646000,'DDH 7'),(10100800,'DDK 9')):
    add((frequency,),'RTTY',f'DWD {name}','RTTY','USB · 50 Bd · przesuw 450 Hz',
        'Morska prognoza pogody, program 1. MHz oznacza środek pary FSK. Dekoder dobiera nastawę USB 1725 Hz poniżej środka.',
        'DWD',dial_hz=frequency-1725,mark=1500,shift=450,baud=50,step='10 Hz')
add((3581500,7047500,14047500,18077500,21067500,28067500,50350000,147555000),
    'CW','W1AW · trening Morse’a','CW','CW · ton 700 Hz','ARRL, USA. Ćwiczenia i biuletyny według rozkładu nadawcy.','ARRL W1AW',step='10 Hz')
add((3597500,7095000,14095000,18102500,21095000,28095000,50350000,147555000),
    'RTTY','W1AW · biuletyn cyfrowy','RTTY','45,45 Bd · ustawienia startowe',
    'W1AW przeplata Baudot z PSK31 i MFSK16. Częstotliwość publikowana przez ARRL jest punktem wyjścia do dostrojenia tonów.',
    'ARRL W1AW',baud=45.45,step='10 Hz')
for frequency,time in ((9620000,'06:30–07:00'),(15460000,'12:00–13:00'),(7375000,'21:30–22:00'),(7220000,'23:00–00:00')):
    add((frequency,),'Radio AM','Radio Romania International','AM','AM · filtr 10 kHz',
        f'Angielski dla Europy Zachodniej, sezon zimowy 2026/27, {time} UTC. Sprawdź komunikaty nadawcy o zmianach.',
        'RRI B26',step='5 kHz',filter_hz=10000)
add((9670000,),'Radio AM','Radio Carpathia · Channel 292','AM','AM · filtr 10 kHz',
    'Trzecia niedziela kwartału (styczeń, kwiecień, lipiec, październik), 13:00 czasu polskiego, według nadawcy.',
    'Radio Carpathia',step='5 kHz',filter_hz=10000)
for frequency,area in ((92400000,'Warszawa'),(102400000,'Warszawa'),(95700000,'Hel'),(106600000,'Solec Kujawski')):
    add((frequency,),'Radio UKF',f'Polskie Radio Jedynka · {area}','WFM','Szerokie FM · mono · filtr 160 kHz',
        'Przykład z wykazu nadawcy. Odbiór zależy od lokalizacji.', 'Polskie Radio',step='100 kHz')
add((145500000,433500000),'FM','FM wywoławcza · IARU R1','NFM','NFM · filtr 12,5 kHz',
    'Punkt wywoławczy używany przez stacje amatorskie, aktywność zależy od lokalizacji.','IARU VHF/UHF',step='12,5 kHz',filter_hz=12500)
for channel in range(16):
    add((446006250+channel*12500,),'PMR446',f'PMR446 kanał {channel+1}','NFM','Analogowe NFM; odstęp kanałów 12,5 kHz',
        'Plan kanałów analogowych. Nie rozpoznaje ani nie dekoduje cyfrowego PMR.','CEPT PMR446',step='12,5 kHz',filter_hz=12500)
extra_channels.populate(add)
# r31: the old PZK examples of 2 m repeaters give way to the full list (przemienniki.eu + przemienniki.net).
BASE_ROWS=tuple(r for r in ROWS if r['group']!='Przemienniki 2 m' and not (r['group']=='Radio UKF' and r['source']=='Polskie Radio'))

def build():
    """Fixed rows + Polish repeaters + FM transmitters (UKE); again after the repeater list is refreshed."""
    import station_data
    rows=[*BASE_ROWS,*station_data.repeater_rows(),*station_data.fm_rows()]
    return tuple(sorted(rows,key=lambda r:(r['frequency'],r['name'])))

ROWS=build()

def reload():
    global ROWS
    ROWS=build()
    return ROWS

def entries(group='Wszystkie',low=500000,high=1766000000,modes=None):
    return tuple(r for r in ROWS if low<=r['frequency']<=high
                 and (group=='Wszystkie' or r['group']==group) and (modes is None or r['mode'] in modes))

def dialog(parent, rows, apply):
    import tkinter as tk
    from tkinter import ttk
    from webbrowser import open_new_tab

    window = tk.Toplevel(parent)
    window.title('Katalog stacji i częstotliwości')
    window.geometry('950x580')
    bar = ttk.Frame(window, padding=8)
    bar.pack(fill='x')
    ttk.Label(bar, text='Szukaj nazwy, MHz lub emisji').pack(side='left')
    query = tk.StringVar(window)
    search = ttk.Entry(bar, textvariable=query)
    search.pack(side='left', fill='x', expand=True, padx=8)
    frame = ttk.Frame(window, padding=(8, 0))
    frame.pack(fill='both', expand=True)
    table = ttk.Treeview(frame, columns=('frequency','name','mode','settings'), show='headings', selectmode='browse')
    table.pack(side='left', fill='both', expand=True)
    for col, label, width in [('frequency','MHz',95),('name','Stacja / zastosowanie',280),('mode','Tryb',55),('settings','Ustawienia odbioru',330)]:
        table.heading(col,text=label)
        table.column(col,width=width,stretch=col in ('name','settings'))
    scroll = ttk.Scrollbar(frame, command=table.yview)
    scroll.pack(side='right', fill='y')
    table.configure(yscrollcommand=scroll.set)
    description = tk.StringVar(window)
    ttk.Label(window,textvariable=description,wraplength=830).pack(fill='x',padx=8,pady=6)

    def selected():
        selection = table.selection()
        return rows[int(selection[0])] if selection else None

    def describe(event=None):
        row = selected()
        if row is None:
            description.set('Wybierz pozycję i kliknij „Ustaw wybraną” albo naciśnij Enter.')
            return
        dial = row.get('dial_hz',row['frequency'])
        tuning = f'Nastawa odbiornika {dial/1e6:.6f} MHz · ' if dial != row['frequency'] else ''
        description.set(f"{tuning}{row['kind']} · Źródło: {row['source']}")

    def filter_rows(*_):
        table.delete(*table.get_children())
        terms = query.get().casefold().replace(',','.').split()
        for index,row in enumerate(rows):
            values = (f"{row['frequency']/1e6:.6f}",row['name'],row['mode'],row['settings'])
            text = ' '.join((*values, row['group'], row['kind'])).casefold().replace(',','.')
            if all(term in text for term in terms):
                table.insert('', 'end', iid=str(index), values=values)
        describe()

    def choose(event=None):
        row = selected()
        if row and apply(row):
            window.destroy()
        return 'break'

    double_click_item = None

    def arm_double_click(event):
        nonlocal double_click_item
        item = table.identify_row(event.y)
        if item and table.identify_region(event.x,event.y) == 'cell':
            double_click_item = item
            return 'break'
        double_click_item = None

    def finish_double_click(event):
        nonlocal double_click_item
        item = double_click_item
        double_click_item = None
        if item is None:
            return
        # Keep the catalog open until the mouse is released over the row.
        if item == table.identify_row(event.y) and table.identify_region(event.x,event.y) == 'cell':
            table.selection_set(item)
            return choose()
        return 'break'

    def source():
        row = selected()
        if row:
            open_new_tab(row['url'])

    query.trace_add('write',filter_rows)
    table.bind('<<TreeviewSelect>>',describe)
    table.bind('<Double-1>',arm_double_click)
    table.bind('<ButtonRelease-1>',finish_double_click)
    table.bind('<Return>',choose)
    buttons = ttk.Frame(window,padding=8)
    buttons.pack(fill='x')
    ttk.Button(buttons,text='Ustaw wybraną',command=choose).pack(side='left')
    ttk.Button(buttons,text='Harmonogram / źródło',command=source).pack(side='left',padx=6)
    ttk.Button(buttons,text='Zamknij',command=window.destroy).pack(side='right')
    filter_rows()
    search.focus_set()
