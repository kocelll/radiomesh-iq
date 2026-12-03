"""MeshCom 4.x LoRa frames (receive only).

Wire format, as sent by the MeshCom firmware (encodeAPRS / decodeAPRS):

    [0]     type: ':' text, '!' position, '@' other APRS data, 'A' ack
    [1..4]  message id, little endian
    [5]     flags: low nibble max hop; 0x80 from server, 0x40 track,
            0x20 app offline, 0x10 mesh
    [6..]   "SRC[,RELAY...]>DEST" + type character + payload, then 0x00
    then    hardware id, modulation id, FCS (2 bytes, big endian:
            sum of all bytes before it), firmware version and more

A '<' first byte is a plain LoRa APRS frame (``<\\xff\\x01`` + TNC2 text).
EU parameters: 433.175 MHz, SF11, 250 kHz, CR 4/6, 32-symbol preamble,
LoRa sync word 0x2B.  Own implementation for RadioMesh IQ (MIT).
"""
import re

from aprs import enrich, parse_tnc2, position

PRESETS = [dict(title='MeshCom EU 433.175 MHz (SF11 · 250 kHz · CR 4/6)',
                frequency='433.175', bandwidth='250', spreading_factor='11', coding_rate='6'),
           dict(title='MeshCom BE / ON 433.175 MHz (SF10 · 125 kHz · CR 4/6)',
                frequency='433.175', bandwidth='125', spreading_factor='10', coding_rate='6')]
TYPES = {0x3A: ':', 0x21: '!', 0x40: '@'}
CALL = re.compile(r'[A-Z0-9]{1,9}(?:-[A-Z0-9]{1,2})?')
HARDWARE = {1: 'TTGO T-Lora', 3: 'TTGO T-Beam', 4: 'TTGO T-Beam (SX1268)', 5: 'TTGO T-Beam AXP', 7: 'RAK4631',
            8: 'Heltec V2.1', 9: 'Heltec V1', 10: 'TTGO T-Beam AXP (SX1262)', 11: 'Heltec WiFi LoRa 32 V1',
            12: 'TTGO T-Beam SX1278', 39: 'Ebyte E22', 43: 'Heltec V3'}


def callsign(text):
    text = text.strip().upper().rstrip('*')
    return text if CALL.fullmatch(text) and re.search('[A-Z]', text) and re.search('[0-9]', text) else None


def parse(raw):
    """Decode one LoRa payload. Returns a record dict or None when it isn't MeshCom."""
    raw = bytes(raw)
    if raw[:1] == b'<':
        line = raw[3:] if raw[:3] == b'<\xff\x01' else raw[1:]
        record = parse_tnc2(line.decode('ascii', errors='replace'))      # read as LoRa APRS ...
        if record:
            record.update(proto='meshcom', meshcom_kind='LoRa APRS')    # ... heard on the MeshCom channel
        return record
    if raw[:1] == b'A' and len(raw) >= 5:
        return dict(proto='meshcom', mc_type='MESHCOM_ACK', meshcom_kind='potwierdzenie',
                    msg_id=int.from_bytes(raw[1:5], 'little'), summary=f'MeshCom ACK {int.from_bytes(raw[1:5], "little"):08X}',
                    confidence='struktura MeshCom', decrypted=True, raw_hex=raw.hex())
    if len(raw) < 16 or raw[0] not in TYPES:
        return None
    kind = TYPES[raw[0]]
    end = raw.find(b'\x00', 6)
    if end < 0 or end + 4 > len(raw):
        return None
    fcs = int.from_bytes(raw[end + 3:end + 5], 'big')
    fcs_ok = (sum(raw[:end + 3]) & 0xFFFF) == fcs
    text = raw[6:end].decode('utf-8', errors='replace')
    gt = text.find('>')
    sep = text.find(kind, gt + 1) if gt > 0 else -1
    if gt < 1 or sep < 0:
        return None
    path = [p.strip().upper().rstrip('*') for p in text[:gt].split(',')]
    right = [p.strip().upper() for p in text[gt + 1:sep].split(',')]
    source = callsign(path[0])
    if not source or not all(callsign(p) for p in path[1:]):
        return None
    target = right[-1]
    if not (target == '*' or target.isdigit() or callsign(target)
            or (kind == '@' and re.fullmatch('[A-Z0-9]{1,9}', target))):   # data frames: e.g. '>HG@' path/neighbour data
        return None
    payload = text[sep + 1:]
    flags = raw[5]
    record = {
        'proto': 'meshcom', 'from': source, 'to': target,
        'path': ','.join(path[1:]), 'relays': path[1:], 'via': right[:-1],
        'msg_id': int.from_bytes(raw[1:5], 'little'), 'max_hop': flags & 0x0F,
        'msg_server': bool(flags & 0x80), 'msg_track': bool(flags & 0x40), 'msg_mesh': bool(flags & 0x10),
        'hw_id': raw[end + 1], 'hardware': HARDWARE.get(raw[end + 1]), 'mod_id': raw[end + 2],
        'fcs_ok': fcs_ok, 'text': payload, 'raw_hex': raw.hex(), 'decrypted': True,
        'mc_channel': ('grupa ' + target) if target.isdigit() else ('wszyscy' if target == '*' else
                       ('prywatna' if callsign(target) else 'dane ' + target)),
        'confidence': ('FCS MeshCom poprawne — bez uwierzytelnienia' if fcs_ok
                       else 'FCS MeshCom błędne — treść niepewna'),
    }
    if len(raw) > end + 5:
        record['fw_version'] = raw[end + 5]
    if kind == '!':
        parsed = position(payload)
        if parsed:
            record['position'], record['comment'] = parsed
            record['lat'], record['lon'] = parsed[0]['latitude'], parsed[0]['longitude']
            alt = re.search(r'/A=(-?\d{1,6})', parsed[1])
            if alt:
                record['position']['altitude_m'] = round(int(alt[1]) * .3048, 1)
            battery = re.search(r'/B=(\d{1,3})', parsed[1])
            if battery:
                record['battery_percent'] = int(battery[1])
        record['mc_type'] = 'MESHCOM_POSITION' if 'position' in record else 'MESHCOM_DATA'
        record['meshcom_kind'] = 'pozycja'
        where = f" | {record['lat']:.5f}, {record['lon']:.5f}" if 'lat' in record else ''
        record['summary'] = f'{source} pozycja{where}'
    elif kind == ':':
        record['mc_type'] = 'MESHCOM_TEXT'
        record['meshcom_kind'] = 'wiadomość'
        record['message_to'] = target
        record['message_text'] = payload
        record['summary'] = f'{source} → {target}: {payload}'
    else:
        record['mc_type'] = 'MESHCOM_DATA'
        record['meshcom_kind'] = 'dane' if callsign(target) or target == '*' or target.isdigit() else f'dane {target}'
        record['summary'] = f'{source} → {target}: {payload}'
    return record


def identity(record):
    """MeshCom carries a message id: the same id from the same sender is one message heard several times."""
    if record.get('msg_id') is None or not record.get('from'):
        return None
    return f"meshcom:{record['from']}:{record['msg_id']:08x}:{record.get('mc_type')}"


def build(kind, msg_id, source, target, payload, *, relays=(), flags=0x05, hw=7, mod=3, fw=0x22):
    """Encode a frame exactly like the firmware (tests and demo data)."""
    head = bytes([ord(kind)]) + int(msg_id).to_bytes(4, 'little') + bytes([flags])
    text = (','.join((source, *relays)) + '>' + target + kind + payload).encode('utf-8')
    body = head + text + b'\x00' + bytes([hw, mod])
    fcs = sum(body) & 0xFFFF
    return body + fcs.to_bytes(2, 'big') + bytes([fw, hw, 0x23])
