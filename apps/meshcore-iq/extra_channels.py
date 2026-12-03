"""More known frequencies for the station catalogue (UX53-r31): marine VHF, CB, railway, satellites, weather fax, time.

Channel plans are standards (ITU, CEPT) or published by operators; railway channels as published by
transportszynowy.pl. Each row keeps its source so the catalogue can open it.
"""
SOURCES = {
    'ITU App. 18': 'https://en.wikipedia.org/wiki/Marine_VHF_radio',
    'CEPT CB': 'https://docdb.cept.org/document/category/ECC_Decisions?status=ACTIVE',
    'Kolej PKP': 'https://www.transportszynowy.pl/Kolej/urzadzenialacznosci',
    'Kolej – hobbyści': 'https://forum.modelarstwo.info/threads/radiotelefony-poci%C4%85gowe-polska-i-zagranica-zdj%C4%99cia.21583/',
    'SatNOGS Meteor': 'https://db.satnogs.org/satellite/59051',
    'ARISS APRS': 'https://www.ariss.org/contact-the-iss.html',
    'DWD faks': 'https://www.dwd.de/EN/specialusers/shipping/broadcast_en/broadcast_fax_112016.pdf?__blob=publicationFile&v=1',
    'NRC CHU': 'https://nrc.canada.ca/en/certifications-evaluations-standards/canadas-official-time/nrc-shortwave-station-broadcasts-chu',
}

MARINE = (
    (16, 156800000, 'Wywoławczy i bezpieczeństwa – zawsze słuchany'),
    (6, 156300000, 'Statek–statek, współpraca SAR'),
    (8, 156400000, 'Statek–statek'),
    (72, 156625000, 'Statek–statek'),
    (77, 156875000, 'Statek–statek'),
    (9, 156450000, 'Porty, piloci, mariny'),
    (10, 156500000, 'Porty, SAR, zwalczanie zanieczyszczeń'),
    (11, 156550000, 'Porty, służba VTS'),
    (12, 156600000, 'Porty, służba VTS'),
    (13, 156650000, 'Bezpieczeństwo żeglugi mostek–mostek'),
    (14, 156700000, 'Porty, służba VTS'),
    (67, 156375000, 'Statek–statek, mały ruch'),
    (68, 156425000, 'Porty, służba VTS'),
    (69, 156475000, 'Porty, statek–statek'),
    (71, 156575000, 'Porty, służba VTS'),
    (73, 156675000, 'Statek–statek, SAR'),
    (74, 156725000, 'Porty, służba VTS'),
)


def populate(add):
    for channel, hz, use in MARINE:
        add((hz,), 'Morskie VHF', f'Kanał {channel:02d} morski', 'NFM', 'NFM · filtr 16 kHz',
            f'{use}. Plan kanałów ITU (Regulamin radiokomunikacyjny, dodatek 18).', 'ITU App. 18',
            step='25 kHz', filter_hz=16000)
    add((156525000,), 'Morskie VHF', 'Kanał 70 · DSC (cyfrowe wywołanie)', 'NFM', 'DSC – tylko podgląd na widmie',
        'Cyfrowe selektywne wywołanie GMDSS. Program nie dekoduje DSC.', 'ITU App. 18', step='25 kHz', filter_hz=16000)
    add((161975000, 162025000), 'Morskie VHF', 'AIS (pozycje statków)', 'NFM', 'AIS – tylko podgląd na widmie',
        'Automatyczny system identyfikacji statków, kanały AIS 1 i AIS 2. Program nie dekoduje AIS.', 'ITU App. 18',
        step='25 kHz', filter_hz=25000)

    starts = (26965, 26975, 26985, 27005, 27015, 27025, 27035, 27055, 27065, 27075, 27085, 27105, 27115, 27125, 27135,
              27155, 27165, 27175, 27185, 27205, 27215, 27225, 27255, 27235, 27245, 27265, 27275, 27285, 27295, 27305,
              27315, 27325, 27335, 27345, 27355, 27365, 27375, 27385, 27395, 27405)
    for channel, khz in enumerate(starts, 1):
        use = 'kanał drogowy (kierowcy)' if channel == 19 else 'kanał wywoławczy' if channel == 9 else 'CB'
        add((khz * 1000,), 'CB', f'CB kanał {channel}', 'AM', 'AM · filtr 10 kHz (w Polsce też FM)',
            f'{use.capitalize()} · raster europejski („piątki”). W Polsce wiele radiotelefonów pracuje w rastrze '
            '„zera”, 5 kHz niżej.', 'CEPT CB', step='5 kHz', filter_hz=10000)
    add((27180000,), 'CB', 'CB kanał 19 · polski raster „zero”', 'AM', 'AM · filtr 10 kHz',
        'Kanał drogowy w rastrze używanym w Polsce (27,185 MHz − 5 kHz).', 'CEPT CB', step='5 kHz', filter_hz=10000)

    for number, hz in ((1, 150100000), (2, 150150000), (3, 150225000), (4, 150325000), (5, 150375000), (6, 150450000),
                       (7, 150575000)):
        add((hz,), 'Kolej', f'PKP kanał pociągowy R{number}', 'NFM', 'NFM · filtr 12,5 kHz',
            'Łączność pociągowa (simpleks). Kanał zależy od linii kolejowej.', 'Kolej PKP', step='12,5 kHz',
            filter_hz=12500)
    for name, hz, use in (('R8', 150500000, 'ratunkowy, dyspozytorzy lokomotywowni'), ('R9', 150200000, 'drogowy'),
                          ('R10', 150350000, 'próby układów RADIO-STOP')):
        add((hz,), 'Kolej', f'PKP kanał {name}', 'NFM', 'NFM · filtr 12,5 kHz',
            f'Kanał {use} – według opisów miłośników kolei.', 'Kolej – hobbyści', step='12,5 kHz', filter_hz=12500)

    add((137900000, 137100000), 'Satelity', 'Meteor-M N2-3 / N2-4 · LRPT', 'WFM', 'LRPT – tylko podgląd na widmie',
        'Rosyjskie satelity pogodowe, obraz cyfrowy LRPT (około 120 kHz). Przelot kilka razy na dobę. '
        'Program nie dekoduje LRPT.', 'SatNOGS Meteor', step='25 kHz')
    add((145825000,), 'Satelity', 'ISS / satelity · APRS 145,825', 'NFM', 'AFSK 1200 · NFM',
        'Przekaźnik pakietowy APRS na ISS i satelitach amatorskich. Dekoder APRS AFSK w programie.', 'ARISS APRS',
        step='12,5 kHz', filter_hz=15000)

    for khz in (3855, 7880, 13882.5):
        hz = int(khz * 1000)
        add((hz,), 'Faks pogodowy', f'DWD Pinneberg · {khz:g} kHz'.replace('.', ','), 'USB', 'USB · faks 120 linii/min',
            'Mapy pogodowe (WEFAX). Odbiór: okno „SSTV / WEFAX”, tryb WEFAX. Nastawa USB 1,9 kHz poniżej.',
            'DWD faks', dial_hz=hz - 1900, step='100 Hz')
    for khz in (3330, 7850, 14670):
        add((khz * 1000,), 'Stacje czasu', 'CHU (Kanada)', 'USB', 'USB lub AM · znaczniki sekund',
            'Kanadyjski wzorzec czasu, zapowiedzi głosowe po angielsku i francusku. Odbiór zależy od propagacji.',
            'NRC CHU', step='100 Hz')
