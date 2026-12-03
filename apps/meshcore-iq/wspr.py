"""Receive WSPR locally through the separate WSJT-X wsprd executable."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave

import numpy as np

from ft8_mode import AUDIO_RATE, SlotDecoder
from platform_paths import resource

INSTALL_URL = 'https://wsjtx.github.io/wsjtx/downloads.html'
SEARCH_LOW, SEARCH_HIGH = 1390, 1610
SPOT = re.compile(
    r'\d{4}\s+(?P<snr>[+-]?\d+)\s+[+-]?\d+\.\d+\s+'
    r'(?P<mhz>\d+\.\d+)\s+[+-]?\d+\s+'
    r'(?P<call>[A-Z0-9/]+|<[A-Z0-9/]+>|<\.\.\.>)\s+'
    r'(?:(?P<grid>[A-R]{2}\d{2}(?:[A-X]{2})?)\s+)?(?P<dbm>\d+)',
    re.IGNORECASE,
)


def executable():
    override = os.environ.get('RADIOMESH_WSPRD')
    name = 'wsprd.exe' if os.name == 'nt' else 'wsprd'
    if override:
        candidates = [Path(override).expanduser()]
    else:
        candidates = [resource('wspr/' + name)]
        on_path = shutil.which(name)
        if on_path:
            candidates.append(Path(on_path))
        if os.name == 'nt':
            drive = os.environ.get('SystemDrive', 'C:')
            candidates.extend(Path(drive + '/' + folder) / 'bin' / name
                              for folder in ('WSJT', 'WSJTX', 'WSJT/WSJTX'))
            for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
                folder = os.environ.get(key)
                if folder:
                    candidates.extend(Path(folder) / app / 'bin' / name
                                      for app in ('WSJT-X', 'wsjtx', 'Programs/WSJT-X'))
        elif os.sys.platform == 'darwin':
            for folder in (Path('/Applications'), Path.home() / 'Applications'):
                candidates.extend(folder.glob('[Ww][Ss][Jj][Tt]*.app/Contents/MacOS/wsprd'))
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return path.resolve()
    raise RuntimeError(f'WSPR wymaga wsprd z WSJT-X. Zainstaluj WSJT-X ({INSTALL_URL}) '
                       'lub ustaw RADIOMESH_WSPRD na pełną ścieżkę do wsprd.')


def parse_output(stdout):
    spots = []
    for line in stdout.splitlines():
        match = SPOT.fullmatch(line.strip())
        if not match:
            continue
        call, grid = match['call'], match['grid']
        spots.append(dict(call=None if call == '<...>' else call.strip('<>'),
                          locator=grid.upper() if grid else None, power_dbm=int(match['dbm']),
                          frequency_hz=round(float(match['mhz']) * 1e6), snr_db=int(match['snr'])))
    return spots


class Decoder(SlotDecoder):
    def __init__(self, on_text, on_status, stop, live=False, *, dial_hz=0):
        self.exe = executable()
        super().__init__(on_text, on_status, stop, live, mode='WSPR')
        self.dial_hz = dial_hz
        self.live = live
        self.cancel = threading.Event()
        self.folder = tempfile.TemporaryDirectory(prefix='radiomesh-wspr-')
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
            self.on_status('WSPR: pominięto okres, poprzednie dekodowanie jeszcze trwa.')

    def decode_slot(self, block, slot):
        pcm = (np.clip(np.nan_to_num(block), -1, 1) * 32767).astype('<i2')
        path = Path(self.folder.name) / '000101_0000.wav'
        # wsprd reads the first 114 seconds even from a full two-minute file.
        pcm = np.pad(pcm[:114 * AUDIO_RATE], (0, max(0, 114 * AUDIO_RATE - len(pcm))))
        with wave.open(str(path), 'wb') as recording:
            recording.setparams((1, 2, AUDIO_RATE, 0, 'NONE', 'not compressed'))
            recording.writeframes(pcm.tobytes())
        command = [str(self.exe), '-f', f'{self.dial_hz/1e6:.6f}', path.name]
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        with subprocess.Popen(command, cwd=self.folder.name, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, creationflags=flags) as process:
            deadline = time.monotonic() + 45
            try:
                while not (self.cancel.is_set() or self.stop.is_set()):
                    if time.monotonic() > deadline:
                        raise RuntimeError('WSPR: przekroczono 45 s dekodowania.')
                    try:
                        out, error = process.communicate(timeout=.1)
                    except subprocess.TimeoutExpired:
                        continue
                    if process.returncode:
                        detail = (error or out).decode(errors='replace').strip()[-1000:]
                        raise RuntimeError(f'WSPR: wsprd zakończył się kodem {process.returncode}. {detail}')
                    spots = parse_output(out.decode(errors='replace'))
                    for spot in spots:
                        call = spot['call'] or 'znak nieustalony'
                        locator = spot['locator'] or 'brak lokatora w ramce'
                        audio_hz = spot['frequency_hz'] - round(self.dial_hz)
                        self.on_text(f'{call} · {locator} · {spot["power_dbm"]} dBm · '
                                     f'SNR {spot["snr_db"]:+d} dB · {audio_hz} Hz audio\n')
                    self.on_status(f'WSPR: okres {slot}, odczytano {len(spots)} stacji.')
                    break
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def finish(self):
        try:
            if not self.live:
                super().finish()
            else:
                self.cancel.set()
                self.worker.shutdown()
                if self.future is not None:
                    self.future.result()
        finally:
            self.folder.cleanup()
