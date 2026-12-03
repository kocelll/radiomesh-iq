"""Plain-language description of a received packet for the route card on the map.

Only what the frame shows: the type, the fields that were decoded, and the route
entries written in the header. Nothing about delivery or positions is guessed.
"""
import math, time

# MeshCore payload types (header bits 2..5) and Meshtastic port names.
KINDS = {
    'ADVERT': ('Ogłoszenie węzła', 'Węzeł ogłasza swoją nazwę, rolę i (jeśli ma) pozycję GPS, żeby inni go znali.'),
    'TXT_MSG': ('Wiadomość prywatna', 'Wiadomość tekstowa do jednej osoby. Treść jest szyfrowana kluczem nadawcy i adresata.'),
    'GRP_TXT': ('Wiadomość na kanale', 'Wiadomość tekstowa do wszystkich na kanale. Czytelna, jeśli znasz klucz kanału.'),
    'GRP_DATA': ('Dane na kanale', 'Dane (nie tekst) wysłane do wszystkich na kanale.'),
    'ACK': ('Potwierdzenie', 'Krótkie potwierdzenie, że wiadomość dotarła do adresata.'),
    'PATH': ('Odpowiedź z trasą', 'Węzeł odsyła znalezioną trasę, żeby kolejne wiadomości szły krócej.'),
    'REQ': ('Zapytanie', 'Zapytanie do węzła (np. o stan lub dane telemetryczne).'),
    'RESPONSE': ('Odpowiedź', 'Odpowiedź węzła na wcześniejsze zapytanie.'),
    'ANON_REQ': ('Zapytanie anonimowe', 'Zapytanie od nieznanego jeszcze nadawcy, np. logowanie do repeatera lub pokoju.'),
    'TRACE': ('Śledzenie trasy', 'Pakiet testowy zbierający po drodze jakość odbioru na kolejnych repeaterach.'),
    'MULTIPART': ('Część większego pakietu', 'Fragment dłuższej transmisji składanej z kilku ramek.'),
    'CONTROL': ('Pakiet sterujący', 'Pakiet sterujący pracą sieci (np. wykrywanie sąsiadów).'),
    'RAW_CUSTOM': ('Pakiet własny', 'Pakiet o własnym formacie aplikacji.'),
    'TEXT_MESSAGE_APP': ('Wiadomość tekstowa', 'Wiadomość tekstowa Meshtastic na kanale lub do jednej osoby.'),
    'POSITION_APP': ('Pozycja GPS', 'Węzeł Meshtastic wysyła swoją pozycję.'),
    'NODEINFO_APP': ('Informacja o węźle', 'Węzeł Meshtastic ogłasza nazwę i model urządzenia.'),
    'TELEMETRY_APP': ('Telemetria', 'Pomiary węzła: bateria, napięcie, czujniki środowiskowe.'),
    'ROUTING_APP': ('Pakiet trasowania', 'Potwierdzenie lub błąd doręczenia w sieci Meshtastic.'),
    'TRACEROUTE_APP': ('Śledzenie trasy', 'Meshtastic sprawdza, przez które węzły idzie pakiet.'),
    'NEIGHBORINFO_APP': ('Sąsiedzi węzła', 'Lista węzłów słyszanych bezpośrednio przez nadawcę.'),
    'WAYPOINT_APP': ('Punkt na mapie', 'Udostępniony punkt (waypoint) z nazwą i pozycją.'),
    'STORE_FORWARD_APP': ('Przechowaj i prześlij', 'Usługa przechowująca wiadomości dla węzłów, które były poza zasięgiem.'),
    'RANGE_TEST_APP': ('Test zasięgu', 'Pakiet testu zasięgu Meshtastic.'),
    'MESHTASTIC_ENCRYPTED': ('Pakiet zaszyfrowany', 'Pakiet Meshtastic, którego nie da się odczytać bez klucza kanału.'),
    'APRS': ('Ramka APRS', 'Ramka APRS (pozycja, status, wiadomość lub inne dane).'),
    'APRS_POSITION': ('Pozycja APRS', 'Stacja APRS podaje swoją pozycję i komentarz.'),
    'APRS_MESSAGE': ('Wiadomość APRS', 'Wiadomość tekstowa APRS do wskazanej stacji.'),
    'APRS_STATUS': ('Status APRS', 'Krótki tekst o stanie stacji APRS.'),
    'APRS_TELEMETRY': ('Telemetria APRS', 'Surowe wartości pomiarów stacji APRS.'),
    'APRS_TELEMETRY_METADATA': ('Opis telemetrii APRS', 'Nazwy i jednostki kanałów telemetrii APRS.'),
    'MESHCOM_TEXT': ('Wiadomość MeshCom', 'Wiadomość tekstowa w sieci MeshCom.'),
    'MESHCOM_POSITION': ('Pozycja MeshCom', 'Stacja MeshCom wysyła swoją pozycję.'),
    'MESHCOM_DATA': ('Dane MeshCom', 'Dane stacji MeshCom (np. telemetria).'),
    'MESHCOM_ACK': ('Potwierdzenie MeshCom', 'Potwierdzenie odebrania wiadomości MeshCom.'),
}
NETWORK_NAMES = {'meshcore': 'MeshCore', 'meshtastic': 'Meshtastic', 'meshcom': 'MeshCom',
                 'lora_aprs': 'LoRa APRS', 'aprs_afsk': 'APRS 1200 Bd'}


def kind(record):
    return record.get('mc_type') or record.get('port_name') or record.get('proto') or '?'


def title(record):
    return KINDS.get(kind(record), (kind(record).replace('_', ' ').capitalize(), ''))[0]


def describe(record):
    """One plain sentence on what this kind of packet is."""
    text = KINDS.get(kind(record), (None, ''))[1]
    if text:
        return text
    network = NETWORK_NAMES.get(record.get('proto'), 'nieznanej sieci')
    return f'Pakiet sieci {network}, typ nierozpoznany przez program.'


def content(record):
    for key in ('text', 'message_text', 'status_text', 'comment', 'summary'):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ''


def number(value, unit):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return f'{value:g} {unit}'
    return None


def when(record):
    value = record.get('received_at')
    try:
        return time.strftime('%H:%M:%S', time.localtime(float(value)))
    except (TypeError, ValueError, OverflowError, OSError):
        return '—'


def card(record, hop_names, region='—', missing_gps=()):
    """Multi-line text for the route card: what it is, where it went, what it carries."""
    lines = [f'{title(record)} · {when(record)}', describe(record), '']
    network = NETWORK_NAMES.get(record.get('proto'), record.get('proto') or '—')
    channel = record.get('mc_channel') or record.get('chan')
    lines.append(f'Sieć: {network}' + (f' · kanał: {channel}' if channel else ''))
    if record.get('proto') == 'meshcore':
        lines.append(f'Region: {region}')
    sender = record.get('mc_name') or record.get('from')
    target = record.get('to') or record.get('message_to')
    lines.append(f'Nadawca: {sender or "nieznany"}' + (f' → adresat: {target}' if target else ''))
    if hop_names:
        lines.append(f'Skoki przez repeatery: {len(hop_names)}')
        lines.append(' → '.join(hop_names))
    elif record.get('proto') == 'meshtastic' and record.get('hops') is not None:
        lines.append(f'Pozostałe skoki (hop limit): {record.get("hops")} · Meshtastic nie zapisuje listy repeaterów')
    else:
        lines.append('Skoki: brak wpisów ścieżki (odbiór bezpośredni albo ścieżka nie jest zapisywana)')
    if missing_gps:
        lines.append('Bez pozycji na mapie: ' + ', '.join(missing_gps[:6]) + ('…' if len(missing_gps) > 6 else ''))
    signal = [s for s in (number(record.get('rssi'), 'dBm'), number(record.get('snr'), 'dB SNR'),
                          f"SF{record['sf']}" if isinstance(record.get('sf'), int) else None,
                          number((record.get('bw') or 0) / 1000 if isinstance(record.get('bw'), (int, float)) else None, 'kHz')) if s]
    if signal:
        lines.append('Odbiór: ' + ' · '.join(signal))
    text = content(record)
    if text:
        lines += ['', 'Treść: ' + (text if len(text) <= 400 else text[:400] + '…')]
    elif record.get('decrypted') is False or kind(record) in ('TXT_MSG', 'MESHTASTIC_ENCRYPTED'):
        lines += ['', 'Treść: zaszyfrowana — brak klucza do odczytu']
    return '\n'.join(lines)


def history_label(record, hop_count):
    hops = f'{hop_count} skok.' if hop_count else 'bez skoków'
    return f'{when(record)} · {title(record)} · {hops}'
