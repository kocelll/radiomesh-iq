"""Streaming Olivia MFSK reception through the standalone GPL modem."""
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading

import numpy as np

from platform_paths import resource

FORMATS = ('4/125', '4/250', '8/250', '4/500', '8/500', '16/500',
           '8/1000', '16/1000', '32/1000', '16/2000', '32/2000')
DEFAULT_FORMAT = '8/250'
DEFAULT_TONE = 1500
BLOCK_BYTES = 1600


def parameters(config):
    mode = config.get('olivia_mode', DEFAULT_FORMAT)
    if mode not in FORMATS:
        raise ValueError('Wybierz format Olivii z listy: liczba tonów / pasmo w Hz.')
    tones, bandwidth = map(int, mode.split('/'))
    center = float(config.get('tone', DEFAULT_TONE))
    if not bandwidth / 2 + 150 <= center <= 3300 - bandwidth / 2:
        raise ValueError('Ton środkowy Olivii jest zbyt blisko krawędzi pasma audio.')
    return tones, bandwidth, center


def executable():
    name = 'radiomesh-olivia.exe' if os.name == 'nt' else 'radiomesh-olivia'
    override = os.environ.get('RADIOMESH_OLIVIA_DECODER')
    path = Path(override).expanduser() if override else resource('olivia/' + name)
    if not override and not path.is_file() and (installed := shutil.which(name)):
        path = Path(installed)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise RuntimeError('Brak pomocnika Olivii. Instrukcja w katalogu olivia-helper opisuje jego budowę.')
    return path.resolve()


def audio_frontend(config, iq):
    _, bandwidth, center = parameters(config)
    if iq:
        from rtty import Audio
        if abs(config['offset']) >= config['rate'] / 2 or abs(config['offset'] + center) + bandwidth / 2 >= config['rate'] / 2:
            raise ValueError('Kanał Olivii jest poza dostępnym pasmem I/Q.')
        return Audio(config['rate'], 8000, True, config['offset'])
    from psk31 import Audio
    if not 8000 <= config['rate'] <= 192000:
        raise ValueError('Olivia: wejście audio 8–192 kHz.')
    return Audio(config['rate'])


class Decoder:
    def __init__(self, config):
        command = [str(executable()), *map(str, parameters(config))]
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self.pending = bytearray()
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.lines.put(line)
        finally:
            self.lines.put(None)

    def _reply(self):
        try:
            line = self.lines.get(timeout=3)
        except queue.Empty as error:
            raise RuntimeError('Pomocnik Olivii nie odpowiedział w ciągu 3 s.') from error
        if line is None:
            raise RuntimeError('Pomocnik Olivii zakończył działanie przed zwróceniem wyniku.')
        return bytes.fromhex(line.decode('ascii')).decode('ascii')

    def _block(self, pcm):
        self.process.stdin.write(pcm)
        self.process.stdin.flush()
        return self._reply()

    def feed(self, samples):
        pcm = np.clip(np.asarray(samples) * 32768, -32768, 32767).astype('<i2')
        self.pending.extend(pcm.tobytes())
        text = []
        try:
            while len(self.pending) >= BLOCK_BYTES:
                text.append(self._block(self.pending[:BLOCK_BYTES]))
                del self.pending[:BLOCK_BYTES]
        except Exception:
            self.close()
            raise
        return ''.join(text)

    def finish(self):
        if self.process.stdin.closed:
            return ''
        try:
            text = self._block(self.pending.ljust(BLOCK_BYTES, b'\0')) if self.pending else ''
            self.process.stdin.close()
            return text + self._reply()
        finally:
            self.close()

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.reader.join()
        self.process.stdin.close()
        self.process.stdout.close()
