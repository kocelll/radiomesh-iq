"""JS8 Normal reception through the standalone JS8Call decoder adapter."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

import numpy as np

from ft8_mode import SlotDecoder
from platform_paths import resource

ALPHABET = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ+-./?'
FIRST, LAST = 1, 2


def executable():
    override = os.environ.get('RADIOMESH_JS8_DECODER')
    name = 'radiomesh-js8.exe' if os.name == 'nt' else 'radiomesh-js8'
    path = Path(override).expanduser() if override else resource('js8/' + name)
    if not override and not path.is_file():
        installed = shutil.which(name)
        if installed:
            path = Path(installed)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise RuntimeError('Brak pomocnika JS8. Umieść radiomesh-js8 w katalogu js8 obok programu '
                           'lub ustaw RADIOMESH_JS8_DECODER. Instrukcja opisuje budowę pomocnika.')
    return path.resolve()


def checksum_valid(body, checksum, width):
    if width == 16:
        crc = 0
        for byte in body.encode('utf-8'):
            crc ^= byte
            for _ in range(8):
                crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    elif width == 32:
        crc = 0xffffffff
        for byte in body.encode('utf-8'):
            crc ^= byte << 24
            for _ in range(8):
                crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
        crc ^= 0xffffffff
    else:
        return False
    try:
        words = [41**2 * ALPHABET.index(checksum[i]) + 41 * ALPHABET.index(checksum[i+1])
                 + ALPHABET.index(checksum[i+2]) for i in range(0, len(checksum), 3)]
    except (ValueError, IndexError):
        return False
    if len(words) != width//16 or any(word > 0xffff for word in words):
        return False
    return crc == (words[0] if width == 16 else (words[0] << 16) | words[1])


@dataclass
class Pending:
    header: dict
    slot: int
    parts: list = field(default_factory=list)


class Messages:
    def __init__(self, publish):
        self.publish = publish
        self.pending = {}

    def show(self, row, text, note=''):
        call = row.get('call')
        sender = call if call and call != '<....>' else 'znak nieustalony'
        prefix = call + ': ' if call else ''
        text = text.removeprefix(prefix).strip() if prefix else text.strip()
        if text:
            self.publish(f'{sender} · {text}{note} · {row["hz"]} Hz · SNR {row["snr"]:+d} dB\n')

    def flush(self, hz):
        message = self.pending.pop(hz)
        text = message.header['text'] + ''.join(message.parts)
        self.show(message.header, text, ' [niepełna wiadomość]')

    def feed(self, rows, slot):
        for hz in tuple(self.pending):
            if self.pending[hz].slot < slot - 1:
                self.flush(hz)
        for row in rows:
            hz = row['hz']
            nearby = [key for key in self.pending if abs(key - hz) <= 10]
            match = nearby[0] if len(nearby) == 1 else None
            last = row['bits'] & LAST
            directed_header = row['kind'] == 'directed' and row.get('buffered')
            compound_header = row['kind'] == 'compound' and row['bits'] & FIRST
            if (directed_header or compound_header) and not last:
                if match is not None:
                    self.flush(match)
                self.pending[hz] = Pending(row, slot)
            elif row['kind'] == 'data' and not row['bits'] & FIRST and match is not None:
                message = self.pending[match]
                if message.slot != slot - 1:
                    self.flush(match)
                    self.show(row, row['text'], ' [fragment]')
                    continue
                message.parts.append(row['text'])
                message.slot = slot
                if last:
                    del self.pending[match]
                    body = ''.join(message.parts).strip()
                    width = message.header.get('checksum', 0)
                    note = ''
                    if width:
                        payload, separator, checksum = body.rpartition(' ')
                        if separator and checksum_valid(payload, checksum, width):
                            body = payload
                        else:
                            note = ' [błąd sumy kontrolnej]'
                    self.show(message.header, message.header['text'] + body, note)
            else:
                if match is not None:
                    self.flush(match)
                self.show(row, row['text'], ' [fragment]' if row['kind'] == 'data' else '')

    def finish(self):
        for hz in tuple(self.pending):
            self.flush(hz)


class Decoder(SlotDecoder):
    def __init__(self, on_text, on_status, stop, live=False):
        self.exe = executable()
        super().__init__(on_text, on_status, stop, live, mode='JS8')
        self.messages = Messages(on_text)
        self.cancel = threading.Event()
        self.worker = ThreadPoolExecutor(max_workers=1) if live else None
        self.future = None

    def feed(self, audio):
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            future.result()
        super().feed(audio)

    def decode(self, block):
        self.slots += 1
        if self.worker is None:
            self.decode_slot(block, self.slots)
        elif self.future is None or self.future.done():
            if self.future is not None:
                self.future.result()
            self.future = self.worker.submit(self.decode_slot, block.copy(), self.slots)
        else:
            self.on_status('JS8: pominięto okres, poprzednie dekodowanie jeszcze trwa.')

    def decode_slot(self, block, slot):
        pcm = (np.clip(np.nan_to_num(block), -1, 1) * 32767).astype('<i2')
        with tempfile.TemporaryDirectory(prefix='radiomesh-js8-') as folder:
            path = Path(folder) / 'slot.pcm'
            np.pad(pcm, (0, self.slot_samples-len(pcm))).tofile(path)
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            with subprocess.Popen([str(self.exe), str(path)], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, creationflags=flags) as process:
                deadline = time.monotonic() + 25
                try:
                    while not (self.stop.is_set() or self.cancel.is_set()):
                        if time.monotonic() > deadline:
                            raise RuntimeError('JS8: przekroczono 25 s dekodowania.')
                        try:
                            out, error = process.communicate(timeout=.1)
                        except subprocess.TimeoutExpired:
                            continue
                        if process.returncode:
                            detail = error.decode(errors='replace').strip()[-1000:]
                            raise RuntimeError(f'JS8: pomocnik zakończył się kodem {process.returncode}. {detail}')
                        rows = json.loads(out)
                        self.messages.feed(rows, slot)
                        self.on_status(f'JS8 Normal: okres {slot} · ramki: {len(rows)}.')
                        break
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()

    def finish(self):
        if self.worker is None:
            super().finish()
        else:
            self.cancel.set()
            self.worker.shutdown()
            if self.future is not None:
                self.future.result()
        self.messages.finish()
