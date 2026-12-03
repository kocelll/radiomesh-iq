"""Local JSON bridge to the standalone dumpvdl2 process."""
import json
import os
from pathlib import Path
from collections import deque
from itertools import chain
from queue import Empty, Queue
import shutil
import subprocess
import threading
import time

import numpy as np

from platform_paths import resource


MODE = 'VDL2 VHF'
CHANNELS = (136_725_000, 136_775_000, 136_875_000, 136_975_000)
CENTER = 136_850_000
RATE = 1_050_000
MAX_PPM = 4
FILTER_CHOICES = ('Wyłączony', *(f'±{value} ppm' for value in range(1,11)))


def command():
    override = os.environ.get('RADIOMESH_DUMPVDL2')
    if override:
        return [str(Path(override).expanduser())]
    name = 'dumpvdl2.exe' if os.name == 'nt' else 'dumpvdl2'
    for path in (resource(f'vdl2/{name}'), resource(f'vdl2-helper/bin/{name}')):
        if path.is_file():
            return [str(path)]
    found = shutil.which(name)
    if found:
        return [found]
    if os.name == 'nt':
        raise RuntimeError('Brak dekodera VDL2. Wypakuj katalog vdl2 obok RadioMesh-IQ.exe.')
    raise RuntimeError('Brak dekodera VDL2. Zbuduj go skryptem vdl2-helper/build.sh lub ustaw RADIOMESH_DUMPVDL2.')


def message(document):
    meta = document.get('vdl2')
    frame = meta.get('avlc') if isinstance(meta, dict) else None
    if not isinstance(frame, dict):
        return None
    stamp = meta.get('t', {})
    received = stamp.get('sec', time.time()) + stamp.get('usec', 0) / 1e6
    source = frame.get('src', {}).get('addr', '—')
    destination = frame.get('dst', {}).get('addr', '—')
    acars = frame.get('acars', {})
    label = acars.get('label') or frame.get('cmd') or frame.get('frame_type', '—')
    frame_type = {'I':'informacyjna', 'S':'nadzorcza', 'U':'sterująca'}.get(frame.get('frame_type'))
    protocol = next((name for key,name in (('acars','ACARS'),('xid','XID'),('x25','X.25')) if key in frame), None)
    return dict(time=received, frequency=meta.get('freq'), source=source,
                destination=destination, label=label, text=acars.get('msg_text', ''),
                frame_type=frame_type, protocol=protocol, command=frame.get('cmd'),
                signal=meta.get('sig_level'), ppm=meta.get('freq_skew'),
                details=json.dumps(document, ensure_ascii=False, indent=2))


class ChannelCopies:
    """Keep the stronger of matching frames seen at once on different channels."""
    hold = .075
    burst_tolerance = .025
    minimum_difference_db = 12

    def __init__(self):
        self.pending = deque()
        self.recent = deque()

    def add(self, item, fingerprint, now):
        self.pending.append((now + self.hold, fingerprint, item))

    def ready(self, now, flush=False):
        while self.recent and self.recent[0][0] <= now:
            self.recent.popleft()
        while self.pending and (flush or self.pending[0][0] <= now):
            _, fingerprint, item = self.pending.popleft()
            strength = item['signal']
            if strength is not None and any(
                other_key == fingerprint and other['frequency'] != item['frequency']
                and abs(other['time'] - item['time']) <= self.burst_tolerance
                and other['signal'] is not None and other['signal'] >= strength + self.minimum_difference_db
                for _, other_key, other in chain(self.pending,self.recent)
            ):
                continue
            self.recent.append((now + .5, fingerprint, item))
            yield item


class Decoder:
    def __init__(self, stop, report, log, sample_format='U8', *, max_ppm=None, deduplicate=True):
        if max_ppm is None:max_ppm=MAX_PPM
        args = [*command(), '--iq-file', '-', '--sample-format', sample_format,
                '--oversample', str(RATE // 105_000), '--centerfreq', str(CENTER),
                '--max-ppm', str(max_ppm),
                '--output', 'decoded:json:file:path=-', *map(str, CHANNELS)]
        self.stop = stop
        self.done = threading.Event()
        self.logs = []
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, creationflags=0x08000000 if os.name == 'nt' else 0)

        records = Queue()

        def read_messages():
            try:
                for line in self.process.stdout:
                    try:
                        document=json.loads(line)
                        item=message(document)
                    except (ValueError, AttributeError, TypeError):
                        continue
                    if item and deduplicate:
                        key=json.dumps(document['vdl2']['avlc'],sort_keys=True,separators=(',',':'))
                        records.put((item,key,time.monotonic()))
                    elif item:
                        report(item)
            finally:
                if deduplicate:records.put(None)

        def publish_messages():
            copies=ChannelCopies()
            while True:
                deadline=copies.pending[0][0] if copies.pending else None
                try:
                    record=records.get(timeout=None if deadline is None else max(0,deadline-time.monotonic()))
                except Empty:
                    for item in copies.ready(time.monotonic()):report(item)
                    continue
                if record is None:
                    for item in copies.ready(time.monotonic(),flush=True):report(item)
                    return
                copies.add(*record)
                if records.empty():
                    for item in copies.ready(time.monotonic()):report(item)

        def read_log():
            for line in self.process.stderr:
                line = line.decode('utf-8', errors='replace').strip()
                if line:
                    self.logs.append(line)
                    del self.logs[:-12]
                    log('VDL2: ' + line)

        def cancel_stalled_write():
            while not self.done.wait(.1):
                if stop.is_set() and not self.done.wait(3):
                    if self.process.poll() is None:
                        self.process.kill()
                    return

        targets=(read_messages,read_log,publish_messages) if deduplicate else (read_messages,read_log)
        self.readers = [threading.Thread(target=target, daemon=True) for target in targets]
        for reader in self.readers:
            reader.start()
        threading.Thread(target=cancel_stalled_write, daemon=True).start()

    def write(self, raw):
        try:
            self.process.stdin.write(raw)
        except BrokenPipeError:
            if not self.stop.is_set():
                self.readers[1].join(.5)
                raise RuntimeError('dumpvdl2 przerwał odbiór. ' + ' '.join(self.logs)) from None

    def feed(self, iq):
        self.write(np.rint(np.asarray(iq, dtype=np.complex64).view(np.float32) * 128 + 127.5)
                   .clip(0, 255).astype(np.uint8).tobytes())

    def finish(self):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2)
        finally:
            self.done.set()
            for reader in self.readers:
                reader.join(1)
            self.process.stdout.close()
            self.process.stderr.close()
        if self.process.returncode and not self.stop.is_set():
            raise RuntimeError('dumpvdl2 zakończył pracę z błędem. ' + ' '.join(self.logs))
