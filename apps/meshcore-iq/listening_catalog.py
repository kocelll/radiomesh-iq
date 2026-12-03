"""Receive presets checked against published operator data."""

SOURCES = {
    'PANSA AIP': 'https://docs.pansa.pl/ais/eaipifr/default_offline_2026-10-29_AIRAC.html',
    'LVNL AIP': 'https://eaip.lvnl.nl/AIRAC%20AMDT%2011-2026_2026_10_29/eAIP/EH-AD%202%20EHAM%201-en-GB.html',
    'ŘLP ČR LKPR': 'https://aim.rlp.cz/eaip/html/eAIP/LK-AD-2.LKPR-en-GB.html',
    'ŘLP ČR LKMT': 'https://aim.rlp.cz/eaip/html/eAIP/LK-AD-2.LKMT-cz-CZ.html',
    'ŘLP ČR LKTB': 'https://aim.rlp.cz/vfrmanual/actual/lktb_text_en.html',
    'PSP i LPR': 'https://www.gov.pl/attachment/a4424551-4af0-4d52-8539-11beaac0c5f5',
    'NIK PSP': 'https://www.nik.gov.pl/kontrole/wyniki-kontroli-nik/pobierz%2Clka~p_24_033_202410211508521729516132~id3~01%2Ctyp%2Ckj.pdf',
    'Morska Służba SAR': 'https://www.sar.gov.pl/uploads/media/Akty_prawne/0001/05/ea2a7be1a4eb3733d526495875b5e85c6cc56b80.pdf',
    'PZK OT20': 'https://ot20.pzk.org.pl/eter/',
    'PZK OT09': 'https://ot09.pzk.org.pl/przemienniki.php',
    'FM Poland SR5RAD': 'https://fm-poland.pl/sr5rad/',
    'ARISS': 'https://www.ariss.org/contact-the-iss.html',
    'Channel 292': 'https://www.channel292.de/',
    'Radio Prague International': 'https://english.radio.cz/ways-listen-8701721',
}

POLAND = {
    'EPWA Warszawa': (('ATIS ARR',120455),('ATIS DEP',123430),('APP',125055),('DEL',121605),('GND',121905),('TWR',118305),('VOLMET',127600)),
    'EPGD Gdańsk': (('ATIS',129630),('APP',127280),('GND',131330),('TWR',118105)),
    'EPKK Kraków': (('APP',121075),('APP',126530),('DEL',121980),('GND',118105),('TWR',123255)),
    'EPKT Katowice': (('ATIS',120230),('APP',135405),('DEL',124080),('GND',121805),('TWR',129255)),
    'EPWR Wrocław': (('ATIS',124330),('APP',128925),('DEL',124565),('GND',121805),('TWR',120255)),
    'EPPO Poznań': (('ATIS',124705),('APP',123040),('DEL',121805),('GND',124140),('TWR',119980)),
    'EPLL Łódź': (('ATIS',135680),('DEL',120005),('TWR',124230)),
    'EPMO Modlin': (('ATIS',136555),('DEL',119680),('TWR',123930)),
    'EPSC Szczecin': (('ATIS',132130),('TWR',121255)),
    'EPRZ Rzeszów': (('ATIS',124955),('APP',133030),('GND',121805),('TWR',126805)),
    'EPLB Lublin': (('TWR',136430),),
    'EPBY Bydgoszcz': (('ATIS',129330),('TWR / AFIS',131005)),
    'EPSY Olsztyn-Mazury': (('TWR / AFIS',118030),),
    'EPZG Zielona Góra': (('TWR',118755),),
    'EPRA Radom': (('GND',119155),('TWR',118430)),
}


def air_channel_hz(channel_khz):
    """Convert an ICAO VHF COM channel designator to the physical carrier."""
    block, suffix = divmod(channel_khz, 25)
    return block * 25000 + {0: 0, 5: 0, 10: 8333, 15: 16667}[suffix]


def add_air(add, airport, country, roles, source, url=None):
    for role, channel in roles:
        narrow = channel % 25 != 0
        label = f'{channel/1000:.3f}'.replace('.', ',')
        add((air_channel_hz(channel),), 'Aircraft',
            f'{airport} {role} · {country} · kanał {label}',
            'AM', 'AM · raster 8,33 kHz · filtr 6 kHz' if narrow else 'AM · raster 25 kHz · filtr 10 kHz',
            'Do nasłuchu. Kolumna MHz podaje nośną, nazwa podaje oznaczenie kanału AIP.',
            source, step='8,333 kHz' if narrow else '25 kHz', filter_hz=6000 if narrow else 10000,
            **({'url': url} if url else {}))


def populate(add):
    for airport, roles in POLAND.items():
        icao = airport.split()[0]
        add_air(add, airport, 'PL', roles, 'PANSA AIP',
                f'https://docs.pansa.pl/ais/eaipifr/AIRAC%20AMDT%2011-26_2026_10_29/eAIP/AD%202%20{icao}%201-en-GB.html#AD2.18_TABLE')
    add_air(add,'EHAM Amsterdam-Schiphol','NL',(('APP',131155),('TWR',119230),('TWR',118105),('TWR',118280),('TWR',135110)),'LVNL AIP')
    add_air(add,'LKPR Praga-Ruzyně','CZ',(('ATIS',122160),('TWR',134560),('TWR zapasowy',118110),('Radar',118310)),'ŘLP ČR LKPR')
    add_air(add,'LKMT Ostrawa','CZ',(('TWR',120805),('TWR zapasowy',118700),('Radar',119375)),'ŘLP ČR LKMT')
    add_air(add,'LKTB Brno-Tuřany','CZ',(('ATIS',131105),('TWR',119605),('GND',125430)),'ŘLP ČR LKTB')
    add((123100000,), 'Aircraft', 'Lotnicza SAR · koordynacja poszukiwań', 'AM', 'AM · raster 25 kHz',
        'Łączność lotnicza podczas poszukiwań i ratownictwa.', 'ICAO EUR', step='25 kHz', filter_hz=10000)

    for frequency, name, source in (
        (149900000,'PSP / LPR · KSWL U02','PSP i LPR'),
        (149950000,'PSP · PSWL U06','NIK PSP'),
        (169000000,'PRM / LPR · kanał współdziałania','PSP i LPR'),
        (156800000,'Morski VHF · kanał 16 · SAR','Morska Służba SAR'),
    ):
        add((frequency,), 'Ratownictwo', name, 'NFM', 'NFM · ustawienie startowe',
            'Kanał współdziałania opisany publicznie. Łączność zależy od miejsca i zdarzenia.',
            source, step='12,5 kHz', filter_hz=12500 if frequency != 156800000 else 16000)

    add((3955000,6070000,9670000), 'Radio AM', 'Channel 292 · Niemcy', 'AM', 'AM · filtr 10 kHz',
        'Programy różnych nadawców według rozkładu stacji.', 'Channel 292', step='5 kHz', filter_hz=10000)
    add((5010000,7780000,9395000,9955000), 'Radio AM', 'Radio Prague International · WRMI', 'AM',
        'AM · filtr 10 kHz', 'Retransmisje WRMI kierowane do Ameryki Północnej. Sprawdź rozkład WRMI.',
        'Radio Prague International', step='5 kHz', filter_hz=10000)
    add((145800000,), 'FM', 'ISS / ARISS · downlink FM', 'NFM', 'FM · nasłuch okazjonalny',
        'Łączność głosowa lub SSTV zgodnie z komunikatami ARISS.', 'ARISS', step='12,5 kHz', filter_hz=15000)
    for frequency, name, source in (
        (145650000,'SR2Z · Gdynia','PZK OT09'),
        (145787500,'SR5RAD · Radom','FM Poland SR5RAD'),
        (145650000,'SR8D · Chotycze','PZK OT20'),
        (145675000,'SR8L · Lublin / Boży Dar','PZK OT20'),
        (145700000,'SR8X · Puławy','PZK OT20'),
        (145712500,'SR8S · Świdnik','PZK OT20'),
    ):
        add((frequency,), 'Przemienniki 2 m', name, 'NFM', 'Wyjście przemiennika · filtr 12,5 kHz',
            'Polska · dane opiekuna lub oddziału PZK.', source, step='12,5 kHz', filter_hz=12500)
