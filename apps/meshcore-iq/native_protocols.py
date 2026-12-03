"""Decode LoRa captures with the C++ PHY and protocol libraries only."""
import ctypes
import json
import os
import re
import sys
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

from aprs import parse_tnc2
from native_lora import engine
from platform_paths import resource


def library_path():
    suffix = {'win32': '.dll', 'darwin': '.dylib'}.get(sys.platform, '.so')
    name = 'radiomesh_mesh_protocols' + suffix
    if os.environ.get('RADIOMESH_MESH_PROTOCOLS'):
        return Path(os.environ['RADIOMESH_MESH_PROTOCOLS']).resolve()
    return resource('native-protocols/' + name)


@lru_cache(maxsize=1)
def library():
    path = library_path()
    try:
        if sys.platform == 'win32':
            with os.add_dll_directory(str(path.parent)):
                dll = ctypes.CDLL(str(path))
        else:
            dll = ctypes.CDLL(str(path))
    except OSError as error:
        raise RuntimeError(f'Nie można załadować dekoderów MeshCore i Meshtastic C++ ({path}).') from error
    dll.rm_mesh_decode_json.argtypes = [ctypes.c_char_p]
    dll.rm_mesh_decode_json.restype = ctypes.c_void_p
    dll.rm_mesh_free_json.argtypes = [ctypes.c_void_p]
    dll.rm_mesh_free_json.restype = None
    return dll


def decode_packets(records, protocols):
    dll = library()
    request = dict(frames=records, protocols=protocols, keys_path=os.environ.get('LORA_KEYS', ''))
    pointer = dll.rm_mesh_decode_json(json.dumps(request).encode('utf-8'))
    if not pointer:
        raise RuntimeError('Dekodery C++ nie zwróciły wyniku.')
    try:
        response = json.loads(ctypes.string_at(pointer))
    finally:
        dll.rm_mesh_free_json(pointer)
    if 'error' in response:
        raise RuntimeError(response['error'])
    return response['frames']


def process_file(path):
    start = time.perf_counter()
    path = Path(path)
    parameters = re.match(r'SF(\d+)_(\d+(?:\.\d+)?)k_(\d+)ksps', path.name)
    if not parameters or path.stat().st_size % np.dtype(np.complex64).itemsize:
        raise ValueError('Niepoprawny zapis fragmentu I/Q.')
    sf, bw, rate = int(parameters[1]), round(float(parameters[2])*1000), int(parameters[3])*1000
    protocols = os.environ.get('LORA_PROTOCOLS', 'meshcore').split(',')
    frames, stats = engine().decode(np.fromfile(path, dtype=np.complex64), rate, bw, sf)
    records = [
        dict(proto='unknown', sf=sf, bw=bw, cr=frame['cr'], phy_crc_ok=True,
             phy_crc_valid=True, sync=f"0x{frame['sync']:02x}", cfo_hz=frame['cfo_hz'],
             capture_offset_seconds=frame['offset_s'], raw_hex=frame['raw'].hex(),
             confidence='CRC PHY', decrypted=False,
             summary=f"{len(frame['raw'])} B · CRC LoRa OK")
        for frame in frames
    ]
    if 'meshcom' in protocols:
        from meshcom import parse as parse_meshcom
        for record, frame in zip(records, frames):
            parsed = parse_meshcom(frame['raw'])
            if parsed:
                parsed.pop('raw_hex', None)
                record.update(parsed)
    elif 'lora_aprs' in protocols:
        for record, frame in zip(records, frames):
            payload = frame['raw'].removeprefix(b'\x3c\xff\x01')
            parsed = parse_tnc2(payload.decode('ascii', errors='replace'))
            if parsed:
                parsed.pop('raw_hex', None)
                record.update(parsed)
    else:
        records = decode_packets(records, protocols)
    for record in records:
        if record['proto'] == 'meshtastic':
            record['port_name'] = record['mc_type'] if record.get('payload_decoded') else None
            record['chan'] = f"0x{record['channel_hash']:02x}"
            record['hops'] = record['hop_limit']
            if record.get('payload_decoded'):
                record['key'] = record['mc_channel'] if record['decrypted'] else 'plain'
        elif record['proto'] == 'meshcore':
            if record.get('mc_identity_verified') and record.get('mc_signature_valid'):
                record['mc_role'] = {1: 'Companion', 2: 'Repeater', 3: 'Room server', 4: 'Sensor'}.get(
                    record.get('mc_node_type'), 'Węzeł')
                record['confidence'] = 'verified'
            elif record.get('mc_mac_valid'):
                record['confidence'] = 'verified'
        print('[PKT] ' + json.dumps(record, ensure_ascii=False))
    print('[NATIVE] ' + json.dumps(dict(engine='C++ PHY + protokoły', seconds=round(time.perf_counter()-start, 6), **stats)))
