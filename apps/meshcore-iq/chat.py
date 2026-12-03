"""Group relayed messages by immutable wire payload, never by displayed text."""
import hashlib
from collections import OrderedDict
from datetime import datetime

def matches_filter(record, network='', channel='', sender='', content=''):
    protocol=record.get('proto')
    if protocol in ('lora_aprs','aprs_afsk'):
        protocol='aprs'
    elif not protocol and record.get('mc_type'):
        protocol='meshcore'
    return (
        (not network or network==protocol)
        and channel in str(record.get('mc_channel',record.get('chan','Kanał nieznany'))).casefold()
        and sender in str(record.get('from') or 'Nadawca nieznany').casefold()
        and content in str(record.get('summary' if protocol in ('aprs','meshcom') else 'text') or '').casefold()
    )

def frame_time(record):
    value=record.get('packet_timestamp')
    if isinstance(value,(int,float)) and not isinstance(value,bool) and 946684800<=value<4102444800:
        return datetime.fromtimestamp(value).astimezone().isoformat(sep=' ',timespec='seconds')+' · ramka'
    if record.get('timestamp_raw'):
        return str(record['timestamp_raw'])+' · ramka APRS'
    value=record.get('received_at')
    return (datetime.fromtimestamp(value).astimezone() if isinstance(value,(int,float)) else datetime.now().astimezone()).isoformat(sep=' ',timespec='seconds')+' · lokalny'

def identity(record):
    if record.get('proto')=='meshcom' and record.get('msg_id') is not None:
        # MeshCom has a message id: copies relayed by other stations are one message.
        from meshcom import identity as meshcom_identity
        return meshcom_identity(record),' → '.join([record.get('from') or '?',*record.get('relays',[])])
    if record.get('proto') in ('lora_aprs','aprs_afsk','meshcom'):
        # APRS has no universal packet ID. Preserve identical beacons/messages
        # as separate receptions; claiming they are retransmissions is unsafe.
        return None, record.get('path') or 'Brak wpisanej trasy APRS'
    if record.get('proto') not in (None, 'meshcore', 'meshtastic') or (record.get('proto') is None and not record.get('mc_type')):
        return None, '— (protokół nierozpoznany; brak ustalonej trasy)'
    try:
        raw = bytes.fromhex(record['raw_hex'])
        if record.get('proto')=='meshtastic':
            if len(raw)<=16:return None,'Niepełna ramka Meshtastic'
            key=hashlib.sha256(b'meshtastic'+raw[:12]+raw[13:14]+raw[16:]).hexdigest()
            return key,f"Hops: {record.get('hops','?')}; relay hash: {raw[14]:02X} (bez pełnej trasy)"
        if not raw or raw[0] >> 6:
            return None, 'Nieznany format trasy'
        pos = 5 if raw[0] & 3 in (0, 3) else 1
        path = raw[pos]
        size, count = (path >> 6) + 1, path & 63
        end = pos + 1 + size * count
        if size > 3 or end >= len(raw):
            return None, 'Niepełna ramka'
        hops = [raw[i:i+size].hex().upper() for i in range(pos+1, end, size)]
        # Header payload type + version and body include encrypted timestamp/MAC.
        # Transport codes, route mode and hop list change during forwarding.
        key = hashlib.sha256(bytes([raw[0] & 252]) + raw[end:]).hexdigest()
        return key, ' → '.join(hops) if hops else 'Brak wpisanej trasy'
    except (KeyError, ValueError, IndexError, TypeError):
        return None, 'Brak danych trasy'

class Messages:
    def __init__(self):
        self.items = OrderedDict()
        self.sequence = 0

    def add(self, record, capture):
        if record.get('proto')=='meshcom' and record.get('mc_type') not in ('MESHCOM_TEXT','APRS_MESSAGE'):
            return None  # MeshCom positions go to the map and node list, not the conversation
        if record.get('mc_type') not in ('GRP_TXT', 'TXT_MSG') and not (record.get('proto')=='meshtastic' and record.get('portnum') in (1,67)) and record.get('proto') not in ('lora_aprs','aprs_afsk','meshcom'):
            return None
        if record.get('proto') not in ('lora_aprs','aprs_afsk','meshcom'):
            plaintext = record.get('proto') == 'meshtastic' and record.get('payload_decoded') and record.get('key') == 'plain'
            if (record.get('decrypted') is False and not plaintext) or not str(record.get('text') or '').strip():
                return None  # Encrypted repeater traffic belongs in the frame list.
        key, route = identity(record)
        self.sequence += 1
        if key is None:
            key = f'unknown-{self.sequence}'  # Do not merge unparseable packets.
        now = datetime.now().strftime('%H:%M:%S')
        if key not in self.items:
            self.items[key] = dict(record=record, first=now, last=now, count=0,
                                   routes=OrderedDict(), captures=[], receptions=[])
        item = self.items[key]
        if record.get('decrypted') or not item['record'].get('decrypted'):
            item['record'] = record
        item['last'] = now
        item['count'] += 1
        item['routes'][route] = item['routes'].get(route, 0) + 1
        item['captures'].append(capture)
        item['receptions'].append({'capture':capture,**record})
        return item
