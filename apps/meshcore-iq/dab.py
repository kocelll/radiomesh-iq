"""DAB+ digital radio (UX53-r35).

rtl_sdr (RTL-SDR Blog V4 driver) sends 8-bit I/Q at 2.048 MS/s through a
pipe into welle-cli (welle.io, GPL-2.0-or-later, separate program).  welle-cli
answers on a local web port: /mux.json (ensemble, stations, DLS text,
quality), /stream/<SId> (WAV + 16-bit PCM, RadioMesh patch) and
/slide/<SId> (MOT slideshow picture).  Nothing here talks to the internet.
"""
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

RATE = 2_048_000
BLOCKS = {  # Band III, ETSI EN 300 401 (kHz)
    '5A': 174928, '5B': 176640, '5C': 178352, '5D': 180064, '6A': 181936, '6B': 183648, '6C': 185360, '6D': 187072,
    '7A': 188928, '7B': 190640, '7C': 192352, '7D': 194064, '8A': 195936, '8B': 197648, '8C': 199360, '8D': 201072,
    '9A': 202928, '9B': 204640, '9C': 206352, '9D': 208064, '10A': 209936, '10B': 211648, '10C': 213360, '10D': 215072,
    '11A': 216928, '11B': 218640, '11C': 220352, '11D': 222064, '12A': 223936, '12B': 225648, '12C': 227360, '12D': 229072,
    '13A': 230784, '13B': 232496, '13C': 234208, '13D': 235776, '13E': 237488, '13F': 239200}
PREF_KEY = 'dab_found'
SCAN_SECONDS = 8          # per block: sync + FIC needs a few seconds
NO_CREATE = 0x08000000 if os.name == 'nt' else 0


def block_hz(block):
    return BLOCKS[block] * 1000


def block_of(hz):
    return min(BLOCKS, key=lambda b: abs(BLOCKS[b] * 1000 - hz)) if 174_000_000 <= hz <= 240_500_000 else None


def welle_command():
    override = os.environ.get('RADIOMESH_WELLE_CLI')
    if override:
        return json.loads(override) if override.startswith('[') else [str(Path(override).expanduser())]
    from platform_paths import resource
    name = 'welle-cli.exe' if os.name == 'nt' else 'welle-cli'
    root = Path(__file__).resolve().parents[2]
    for path in (resource(f'dab/{name}'), root / 'tools/vendor/dab/windows-bundle' / name,
                 root / 'tools/vendor/dab/build-win/bin' / name):
        if path.is_file():
            return [str(path)]
    found = shutil.which(name)
    if found:
        return [found]
    if os.name == 'nt':
        raise RuntimeError('Brak dekodera DAB+ (welle-cli). Wypakuj katalog dab obok RadioMesh-IQ.exe.')
    raise RuntimeError('Brak welle-cli. Zainstaluj welle.io (np. sudo apt install welle.io) lub ustaw RADIOMESH_WELLE_CLI.')


# -- remembered multiplexes ------------------------------------------------
def found():
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        value = data.get(PREF_KEY, {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        value = {}
    return {b: v for b, v in value.items() if b in BLOCKS and isinstance(v, dict)} if isinstance(value, dict) else {}


def remember(block, label, count, rows=None):
    import preferences
    target = preferences.path()
    try:
        try:
            data = json.loads(target.read_text(encoding='utf-8'))
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        known = data.get(PREF_KEY) if isinstance(data.get(PREF_KEY), dict) else {}
        if count:
            entry = dict(label=str(label or '').strip(), services=int(count), time=int(time.time()))
            # UX53-r40: the station names too, for the Radio FM · DAB+ list (no need to tune first).
            stations = [dict(sid=str(r['sid']), label=str(r.get('label') or r['sid'])[:40]) for r in rows or ()][:80]
            if not stations and isinstance(known.get(block), dict):
                stations = known[block].get('stations') or []
            if stations:
                entry['stations'] = stations
            known[block] = entry
        else:
            known.pop(block, None)
        data[PREF_KEY] = known
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.dab.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


def stations(block):
    """Stations remembered for one multiplex: [{'sid', 'label'}] (UX53-r40)."""
    value = found().get(block) or {}
    rows = value.get('stations') if isinstance(value.get('stations'), list) else []
    return [r for r in rows if isinstance(r, dict) and r.get('sid')]


def _prefs():
    import preferences
    try:
        data = json.loads(preferences.path().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def last(block):
    value = _prefs().get('dab_last')
    return value.get(block) if isinstance(value, dict) else None


def save_last(block, sid):
    import preferences
    target = preferences.path()
    data = _prefs()
    value = data.get('dab_last') if isinstance(data.get('dab_last'), dict) else {}
    value[block] = sid
    data['dab_last'] = value
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.dab.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


# -- mux.json -> plain rows -------------------------------------------------
def _label(value):
    if isinstance(value, dict):
        return str(value.get('label') or '').strip(), str(value.get('shortlabel') or '').strip()
    return str(value or '').strip(), ''


def ensemble(mux):
    label, short = _label((mux.get('ensemble') or {}).get('label'))
    demod = mux.get('demodulator') or {}
    fic = (demod.get('fic') or {}).get('numcrcerrors')
    return dict(label=label, short=short, snr=demod.get('snr'), fic_errors=fic,
                correction=demod.get('frequencycorrection'))


def services(mux):
    rows = []
    for s in mux.get('services') or []:
        label, short = _label(s.get('label'))
        comps = s.get('components') or []
        audio = next((c for c in comps if c.get('transportmode') == 'audio'), None)
        if audio is None:
            continue                       # data-only services are not listened to
        sub = audio.get('subchannel') or {}
        kind = 'DAB+' if audio.get('ascty') == 63 else 'DAB' if audio.get('ascty') == 0 else 'DAB+'
        errors = s.get('errorcounters') or {}
        rows.append(dict(sid=str(s.get('sid')), label=label or str(s.get('sid')), short=short, kind=kind,
                         kbps=sub.get('bitrate'), pty=s.get('ptystring') or '', dls=str((s.get('dls') or {}).get('label') or '').strip(),
                         mot=(s.get('mot') or {}).get('time') or 0, samplerate=s.get('samplerate') or 0,
                         errors=(errors.get('frameerrors') or 0) + (errors.get('rserrors') or 0) + (errors.get('aacerrors') or 0)))
    return sorted(rows, key=lambda r: r['label'].casefold())


def quality(info, rows=None, playing=None):
    """Short human text: SNR, FIC CRC errors and audio errors of the playing station."""
    parts = []
    if isinstance(info.get('snr'), (int, float)):
        snr = info['snr']
        word = 'bardzo dobry' if snr >= 15 else 'dobry' if snr >= 10 else 'słaby' if snr >= 6 else 'za słaby'
        parts.append(f'SNR {snr:.1f} dB ({word})')
    if isinstance(info.get('fic_errors'), int):
        parts.append(f'błędy FIC: {info["fic_errors"]}')
    row = next((r for r in rows or () if r['sid'] == playing), None)
    if row:
        if row['kbps']:
            parts.append(f"{row['kind']} {row['kbps']} kb/s")
        parts.append(f"błędy audio: {row['errors']}")
    return ' · '.join(parts)


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class Session:
    """One multiplex: rtl_sdr | welle-cli, polled once a second."""

    def __init__(self, block, gain=None, ppm=0, index=0, on_mux=None, on_error=None, poll=1.0):
        self.block, self.gain, self.ppm, self.index = block, gain, ppm, index
        self.on_mux, self.on_error, self.poll = on_mux, on_error, poll
        self.port = None
        self.processes = []
        self.stopped = threading.Event()
        self.audio_stop = threading.Event()
        self.audio_thread = None
        self.mux = {}
        self.volume = 0.5
        self.device = None

    # -- processes --
    def start(self):
        from rtl_input import executable
        override = os.environ.get('RADIOMESH_DAB_RTL')   # tests: JSON list
        rtl = (json.loads(override) if override else [str(executable())]) + ['-d', str(self.index), '-f', str(block_hz(self.block)), '-s', str(RATE)]
        if self.gain not in (None, 0, '0', ''):
            rtl += ['-g', str(self.gain)]
        if self.ppm:
            rtl += ['-p', str(int(self.ppm))]
        rtl.append('-')
        self.port = _free_port()
        source = subprocess.Popen(rtl, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_CREATE)
        try:
            decoder = subprocess.Popen(welle_command() + ['-f', '-', '-w', str(self.port), '-O', 'pcm'],
                                       stdin=source.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=NO_CREATE)
        except Exception:
            source.kill()
            raise
        source.stdout.close()
        self.processes = [source, decoder]
        threading.Thread(target=self._poll, daemon=True).start()
        return self

    def alive(self):
        return bool(self.processes) and all(p.poll() is None for p in self.processes)

    def _rtl_problem(self):
        source = self.processes[0] if self.processes else None
        if source is None or source.poll() is None:
            return ''
        try:
            text = source.stderr.read().decode('utf-8', 'replace')
        except (OSError, ValueError):
            text = ''
        if 'usb_open error' in text or 'Failed to open' in text:
            return 'RTL-SDR jest zajęty przez inny program albo niepodłączony. Zatrzymaj inny odbiór i spróbuj ponownie.'
        return 'rtl_sdr zakończył pracę.' + (' ' + text.strip().splitlines()[-1] if text.strip() else '')

    def _poll(self):
        time.sleep(1.0)
        while not self.stopped.is_set():
            if not self.alive():
                problem = self._rtl_problem() or 'Dekoder DAB+ zakończył pracę.'
                if self.on_error and not self.stopped.is_set():
                    self.on_error(problem)
                return
            try:
                self.mux = json.loads(self.get('/mux.json', timeout=2))
                if self.on_mux:
                    self.on_mux(self.mux)
            except (OSError, ValueError):
                pass
            self.stopped.wait(self.poll)

    def get(self, path, timeout=5):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.port}{path}', timeout=timeout) as r:
            return r.read()

    def slide(self, sid):
        try:
            data = self.get(f'/slide/{sid}', timeout=3)
        except (OSError, ValueError):
            return None
        return data or None

    # -- audio --
    def play(self, sid):
        self.stop_audio()
        self.audio_stop = threading.Event()
        self.audio_thread = threading.Thread(target=self._audio, args=(sid, self.audio_stop), daemon=True)
        self.audio_thread.start()

    def _audio(self, sid, stop):
        import numpy as np
        import sounddevice as sd
        try:
            response = urllib.request.urlopen(f'http://127.0.0.1:{self.port}/stream/{sid}', timeout=20)
        except OSError as error:
            if self.on_error and not stop.is_set():
                self.on_error(f'Brak dźwięku stacji: {error}')
            return
        with response:
            header = b''
            while len(header) < 44 and not stop.is_set():
                chunk = response.read(44 - len(header))
                if not chunk:
                    return
                header += chunk
            if stop.is_set():
                return
            rate = int.from_bytes(header[24:28], 'little') or 48000
            channels = int.from_bytes(header[22:24], 'little') or 2
            with sd.OutputStream(device=self.device, samplerate=rate, channels=channels, dtype='float32') as out:
                rest = b''
                while not stop.is_set():
                    chunk = response.read(4096)
                    if not chunk:
                        break
                    chunk = rest + chunk
                    usable = len(chunk) - len(chunk) % (2 * channels)
                    rest = chunk[usable:]
                    samples = np.frombuffer(chunk[:usable], dtype='<i2').astype(np.float32) / 32768.0
                    out.write((samples * float(self.volume)).reshape(-1, channels))

    def stop_audio(self):
        self.audio_stop.set()
        thread = self.audio_thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        self.audio_thread = None

    def stop(self):
        self.stopped.set()
        self.stop_audio()
        for process in reversed(self.processes):
            try:
                process.kill()
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.processes = []


def scan(blocks, on_block, stop, gain=None, ppm=0, index=0, seconds=SCAN_SECONDS, session=Session):
    """Try each block in turn; on_block(block, label, rows) for every block (rows empty = nothing)."""
    result = {}
    for block in blocks:
        if stop.is_set():
            break
        current = session(block, gain=gain, ppm=ppm, index=index, poll=0.5)
        error = []
        current.on_error = error.append
        current.start()
        label, rows = '', []
        try:
            deadline = time.time() + seconds
            while time.time() < deadline and not stop.is_set() and not error:
                time.sleep(0.25)
                mux = current.mux
                rows = services(mux) if mux else []
                if rows:
                    label = ensemble(mux)['label']
                    time.sleep(1.0)                      # let the rest of the FIC arrive
                    rows = services(current.mux) or rows
                    break
        finally:
            current.stop()
        if error and 'zajęty' in error[0]:
            raise RuntimeError(error[0])
        result[block] = (label, rows)
        remember(block, label, len(rows), rows)
        on_block(block, label, rows)
    return result
