"""Band groups for the Radio window: amateur bands split by the IARU Region 1 band plan,
broadcast, aviation and other services. Pure data and lookups (no Tk).

Amateur HF segments: IARU Region 1 HF band plan (2016, edition 2020), merged into
what a listener needs: CW, digital (narrow band / digimodes) and phone (all modes).
VHF/UHF: IARU Region 1 VHF Handbook (144-146 MHz, 430-440 MHz).
Activity centres (FT8, FT4, WSPR, JS8) come from digital_presets, which the decoders use.
"""
from digital_presets import BANDS as FT8, FT4_BANDS as FT4, WSPR_BANDS as WSPR, JS8_BANDS as JS8

SOURCES = ('https://www.irts.ie/dnloads/IARU-R1-Bandplan-HF-2020.pdf',
           'https://www.iaru-r1.org/reference/band-plans')

KIND_LABELS = {'cw': 'CW', 'digi': 'Cyfrowe', 'phone': 'SSB / wszystkie', 'all': 'Wszystkie emisje',
               'beacon': 'Beacony', 'fm': 'FM simplex', 'repeater': 'Przemienniki', 'sat': 'Satelity',
               'am': 'AM', 'wfm': 'FM szerokie', 'data': 'Dane / pakiety'}
KIND_COLORS = {'cw': '#c58b2a', 'digi': '#3f8fd2', 'phone': '#4f9b5b', 'all': '#4f9b5b', 'beacon': '#9a6fc0',
               'fm': '#2fa39a', 'repeater': '#2f7f9a', 'sat': '#c0607a', 'am': '#8a8a8a', 'wfm': '#8a8a8a',
               'data': '#3f8fd2'}


def _ham(name, segments, spots=()):
    lo, hi = segments[0][0], segments[-1][1]
    return dict(name=name, low=lo, high=hi, segments=[dict(low=a, high=b, kind=k, note=n) for a, b, k, n in segments],
                spots=list(spots))


def _spots(band, extra=()):
    rows = []
    for label, table, mode in (('FT8', FT8, 'FT8'), ('FT4', FT4, 'FT4'), ('WSPR', WSPR, 'WSPR'), ('JS8', JS8, 'JS8')):
        value = table.get(band)
        if value is None:
            continue
        hz = value[2] if isinstance(value, tuple) else value
        rows.append(dict(name=label, hz=int(hz), mode=mode))
    rows.extend(dict(name=n, hz=int(h), mode=m) for n, h, m in extra)
    return sorted(rows, key=lambda r: r['hz'])


HAM = [
    _ham('160 m', [(1810000, 1838000, 'cw', 'CW; 1836 kHz QRP'), (1838000, 1843000, 'digi', 'wąskie emisje, cyfrowe'),
                   (1843000, 2000000, 'phone', 'wszystkie emisje, LSB')], _spots('160 m')),
    _ham('80 m', [(3500000, 3570000, 'cw', 'CW; 3560 kHz QRP'), (3570000, 3620000, 'digi', 'cyfrowe, stacje automatyczne'),
                  (3620000, 3800000, 'phone', 'LSB; 3690 QRP, 3735 SSTV, 3760 łączność kryzysowa')],
         _spots('80 m', [('PSK31', 3580000, 'PSK31'), ('SSTV', 3735000, 'LSB')])),
    _ham('60 m', [(5351500, 5354000, 'cw', 'CW i wąskie emisje'), (5354000, 5366000, 'phone', 'USB'),
                  (5366000, 5366500, 'digi', 'słabe sygnały, wąskie')], _spots('60 m')),
    _ham('40 m', [(7000000, 7040000, 'cw', 'CW; 7030 kHz QRP'), (7040000, 7060000, 'digi', 'cyfrowe, stacje automatyczne'),
                  (7060000, 7200000, 'phone', 'LSB; 7090 QRP, 7110 łączność kryzysowa, 7165 SSTV')],
         _spots('40 m', [('PSK31', 7040000, 'PSK31'), ('SSTV', 7165000, 'LSB')])),
    _ham('30 m', [(10100000, 10130000, 'cw', 'CW; 10116 kHz QRP'), (10130000, 10150000, 'digi', 'tylko CW i cyfrowe')],
         _spots('30 m', [('PSK31', 10142000, 'PSK31')])),
    _ham('20 m', [(14000000, 14070000, 'cw', 'CW; 14060 kHz QRP'), (14070000, 14099000, 'digi', 'cyfrowe; RTTY, PSK31'),
                  (14099000, 14101000, 'beacon', 'beacony NCDXF'), (14101000, 14125000, 'digi', 'cyfrowe, stacje automatyczne'),
                  (14125000, 14350000, 'phone', 'USB; 14195 DX, 14230 SSTV, 14300 łączność kryzysowa')],
         _spots('20 m', [('PSK31', 14070000, 'PSK31'), ('RTTY', 14083000, 'RTTY'), ('SSTV', 14230000, 'USB')])),
    _ham('17 m', [(18068000, 18095000, 'cw', 'CW; 18086 kHz QRP'), (18095000, 18109000, 'digi', 'cyfrowe'),
                  (18109000, 18111000, 'beacon', 'beacony NCDXF'), (18111000, 18168000, 'phone', 'USB')],
         _spots('17 m', [('PSK31', 18100000, 'PSK31')])),
    _ham('15 m', [(21000000, 21070000, 'cw', 'CW; 21060 kHz QRP'), (21070000, 21149000, 'digi', 'cyfrowe; RTTY, PSK31'),
                  (21149000, 21151000, 'beacon', 'beacony NCDXF'), (21151000, 21450000, 'phone', 'USB; 21340 SSTV')],
         _spots('15 m', [('PSK31', 21070000, 'PSK31'), ('SSTV', 21340000, 'USB')])),
    _ham('12 m', [(24890000, 24915000, 'cw', 'CW; 24906 kHz QRP'), (24915000, 24929000, 'digi', 'cyfrowe'),
                  (24929000, 24931000, 'beacon', 'beacony NCDXF'), (24931000, 24990000, 'phone', 'USB')],
         _spots('12 m', [('PSK31', 24920000, 'PSK31')])),
    _ham('10 m', [(28000000, 28070000, 'cw', 'CW; 28060 kHz QRP'), (28070000, 28190000, 'digi', 'cyfrowe'),
                  (28190000, 28225000, 'beacon', 'beacony'), (28225000, 29100000, 'phone', 'USB; 28680 SSTV'),
                  (29100000, 29300000, 'fm', 'FM simplex, cyfrowe'), (29300000, 29510000, 'sat', 'satelity'),
                  (29520000, 29700000, 'repeater', 'przemienniki FM, 29.600 wywoławcza')],
         _spots('10 m', [('PSK31', 28120000, 'PSK31'), ('SSTV', 28680000, 'USB'), ('FM wywoławcza', 29600000, 'NFM')])),
    _ham('6 m', [(50000000, 50100000, 'cw', 'CW, beacony'), (50100000, 50500000, 'phone', 'SSB; 50.150 wywoławcza'),
                 (50500000, 52000000, 'all', 'wszystkie emisje, FM')],
         _spots('6 m')),
    _ham('2 m', [(144000000, 144025000, 'sat', 'satelity (downlink)'), (144025000, 144150000, 'cw', 'CW, EME; 144.050 wywoławcza'),
                 (144150000, 144400000, 'phone', 'SSB, CW, cyfrowe; 144.300 SSB'), (144400000, 144490000, 'beacon', 'beacony'),
                 (144500000, 144794000, 'all', 'wszystkie emisje; 144.500 SSTV, 144.600 RTTY'),
                 (144794000, 144990000, 'data', 'cyfrowe; 144.800 APRS'),
                 (144990000, 145194000, 'repeater', 'wejścia przemienników'),
                 (145194000, 145594000, 'fm', 'FM simplex; 145.500 wywoławcza'),
                 (145594000, 145794000, 'repeater', 'wyjścia przemienników'),
                 (145794000, 146000000, 'sat', 'łączność kosmiczna, satelity; ISS 145.800')],
         _spots('2 m', [('APRS', 144800000, 'NFM'), ('FM wywoławcza', 145500000, 'NFM'), ('ISS', 145800000, 'NFM')])),
    _ham('70 cm', [(430000000, 432000000, 'all', 'wszystkie emisje, przemienniki (plan krajowy)'),
                   (432000000, 432100000, 'cw', 'CW, EME; 432.050 wywoławcza'), (432100000, 432400000, 'phone', 'SSB; 432.200 wywoławcza'),
                   (432400000, 432490000, 'beacon', 'beacony'), (432500000, 433000000, 'all', 'wszystkie emisje'),
                   (433000000, 433400000, 'repeater', 'przemienniki (plan krajowy)'),
                   (433400000, 433600000, 'fm', 'FM simplex; 433.500 wywoławcza'),
                   (433600000, 435000000, 'all', 'wszystkie emisje; 433.775 LoRa APRS'),
                   (435000000, 438000000, 'sat', 'satelity'), (438000000, 440000000, 'repeater', 'przemienniki, cyfrowe')],
         _spots('70 cm', [('FM wywoławcza', 433500000, 'NFM'), ('LoRa APRS', 433775000, 'NFM'), ('MeshCom', 433175000, 'NFM')])),
]

OTHER = {
    'Radiofonia': [
        dict(name='Fale średnie', low=531000, high=1611000, kind='am'),
        dict(name='KF 49 m', low=5900000, high=6200000, kind='am'), dict(name='KF 41 m', low=7200000, high=7450000, kind='am'),
        dict(name='KF 31 m', low=9400000, high=9900000, kind='am'), dict(name='KF 25 m', low=11600000, high=12100000, kind='am'),
        dict(name='KF 19 m', low=15100000, high=15800000, kind='am'), dict(name='KF 16 m', low=17480000, high=17900000, kind='am'),
        dict(name='KF 13 m', low=21450000, high=21850000, kind='am'),
        dict(name='UKF FM', low=87500000, high=108000000, kind='wfm'),
    ],
    'Lotnictwo': [
        dict(name='Lotnicze VHF AM', low=118000000, high=137000000, kind='am', dial=121500000),
        dict(name='Lotnicze UHF AM', low=225000000, high=400000000, kind='am'),
    ],
    'Inne': [
        dict(name='Morskie VHF', low=156000000, high=162050000, kind='fm', dial=156800000),
        dict(name='Radiosondy', low=400150000, high=406000000, kind='fm', dial=403000000),
        dict(name='ISM 433', low=433050000, high=434790000, kind='fm', dial=433920000),
        dict(name='PMR446', low=446000000, high=446200000, kind='fm', dial=446006250),
        dict(name='Satelity NOAA / Meteor', low=137000000, high=138000000, kind='wfm', dial=137100000),
    ],
}

MESH = [
    dict(name='MeshCore + Meshtastic EU868', hz=869525000, mesh='meshcore'),
    dict(name='Meshtastic EU868', hz=869525000, mesh='meshtastic'),
    dict(name='MeshCom 433.175', hz=433175000, mesh='meshcom'),
    dict(name='LoRa APRS 433.775', hz=433775000, mesh='lora_aprs'),
    dict(name='APRS 144.800 (AFSK)', hz=144800000, mesh='aprs_afsk'),
]

GROUPS = ('Krótkofalarskie', 'Sieci mesh i APRS', *OTHER)

MODE_OF_KIND = {'cw': 'CW', 'digi': 'Auto', 'beacon': 'CW', 'fm': 'NFM', 'repeater': 'NFM', 'sat': 'NFM',
                'am': 'AM', 'wfm': 'WFM', 'data': 'NFM'}


def sideband(hz):
    return 'LSB' if hz < 10000000 and not 5351500 <= hz <= 5366500 else 'USB'   # 60 m: USB by convention


def mode_for(kind, hz):
    if kind in ('phone', 'all'):
        return sideband(hz) if hz < 30000000 or kind == 'phone' else 'NFM'
    return MODE_OF_KIND.get(kind, 'Auto')


def ham_band(hz):
    return next((b for b in HAM if b['low'] <= hz <= b['high']), None)


def place(hz):
    """(group, band_name, segment or None) for a frequency, or None outside every list."""
    band = ham_band(hz)
    if band:
        segment = next((s for s in band['segments'] if s['low'] <= hz < s['high']), None)
        return 'Krótkofalarskie', band['name'], segment
    for group, rows in OTHER.items():
        for row in rows:
            if row['low'] <= hz <= row['high']:
                return group, row['name'], None
    return None


def caption(hz):
    """Short text for the header: '40 m · Cyfrowe' or 'UKF FM'."""
    found = place(hz)
    if not found:
        return ''
    _, band, segment = found
    plan = ham_band(hz)
    spot = next((s for s in (plan['spots'] if plan else ()) if 0 <= hz - s['hz'] < 3000), None)
    if spot:
        return f"{band} · {spot['name']}"
    return f"{band} · {KIND_LABELS[segment['kind']]}" if segment else band


def segment_target(band, segment):
    """Where to tune and which mode to use when a segment is picked."""
    spots = [s for s in band['spots'] if segment['low'] <= s['hz'] < segment['high']]
    if segment['kind'] in ('digi', 'data', 'sat', 'fm') and spots:
        first = next((s for s in spots if s['mode'] == 'FT8'), spots[0])
        return first['hz'], first['mode']
    hz = segment['low'] + min(20000, (segment['high'] - segment['low']) // 2)
    if segment['kind'] in ('phone', 'all') and segment['high'] - segment['low'] > 60000:
        hz = segment['low'] + 30000
    return int(hz), mode_for(segment['kind'], hz)


def segments_between(low, high):
    """Plan segments overlapping [low, high] for drawing on the spectrum."""
    rows = []
    for band in HAM:
        if band['high'] < low or band['low'] > high:
            continue
        rows.extend(dict(s, band=band['name']) for s in band['segments'] if s['high'] > low and s['low'] < high)
    return rows
