"""Reusable processes with file IPC for windowed Windows builds."""
import atexit
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

class Client:
    def __init__(self):
        self.process = None
        self.signature = None
        self.workspace = None
        self.lock = threading.RLock()
        self.disabled = False

    def close(self):
        with self.lock:
            process, self.process = self.process, None
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.wait()
            if self.workspace is not None:
                self.workspace.cleanup()
                self.workspace = None

    def start(self, env):
        # LoRa settings belong to each request. Changing protocols must not
        # repeatedly unpack/start the one-file EXE and import NumPy/SciPy.
        signature = tuple(sorted((k,v) for k,v in env.items() if not k.startswith('LORA_')))
        with self.lock:
            if self.disabled:
                raise RuntimeError('Dekoder został zamknięty.')
            if self.process is None or self.process.poll() is not None or self.signature != signature:
                self.close()
                self.workspace = tempfile.TemporaryDirectory(prefix='radiomesh-decoder-ipc-')
                ipc = Path(self.workspace.name)
                command = ([sys.executable, '--decoder-server', str(ipc)] if getattr(sys, 'frozen', False)
                           else [sys.executable, str(Path(__file__).with_name('decoder_service.py')), str(ipc)])
                self.process = subprocess.Popen(command, env=env, cwd=Path(__file__).parent,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=0x08000000 if os.name == 'nt' else 0)
                self.signature = signature

    def run(self, capture, logfile, env, timeout):
        deadline = time.monotonic() + timeout
        with self.lock:
            self.start(env)
            process = self.process
            ipc = Path(self.workspace.name)
            pending = ipc/'request.tmp'
            pending.write_text(json.dumps({'capture': str(capture.resolve()), 'log': str(logfile.resolve()),
                'lora_env': {k:v for k,v in env.items() if k.startswith('LORA_')}}), encoding='utf-8')
            pending.replace(ipc/'request.json')
        try:
            while not (ipc/'response.json').exists():
                if process.poll() is not None:
                    raise RuntimeError('Proces dekodera zakończył się przed zwróceniem wyniku.')
                if time.monotonic() >= deadline:
                    raise TimeoutError(f'Dekoder przekroczył limit {timeout} s.')
                time.sleep(.01)
            result = read_response(ipc/'response.json', deadline)
            if not result.get('ok'):
                # The service may fail before it opens the log (request, folder): keep its traceback there.
                error = str(result.get('error') or '').strip()
                if error:
                    try:
                        with open(logfile, 'a', encoding='utf-8') as output:
                            output.write('\n[serwis dekodera] ' + error + '\n')
                    except OSError:
                        pass
                raise RuntimeError('Błąd dekodera; sprawdź ' + str(logfile) + (': ' + error.splitlines()[-1] if error else ''))
            if isinstance(result.get('metrics'),dict):
                try:logfile.with_suffix('.metrics.json').write_text(json.dumps(result['metrics']),encoding='utf-8')
                except OSError:pass
            return logfile.read_text(encoding='utf-8')
        except Exception:
            self.close()
            raise

def read_response(path, deadline):
    """Read and remove the decoder's reply. On Windows a just-renamed file can stay
    locked for a moment (antivirus scan, indexer): retry instead of failing the fragment."""
    while True:
        try:
            result = json.loads(path.read_text(encoding='utf-8'))
            path.unlink()
            return result
        except (PermissionError, json.JSONDecodeError):
            if time.monotonic() >= deadline + 2:
                raise
            time.sleep(.05)


def capacity():
    """Decoder processes: one per spare CPU core, 2 to 6 (RADIOMESH_DECODERS overrides)."""
    try:
        wanted = int(os.environ.get('RADIOMESH_DECODERS', '0'))
    except ValueError:
        wanted = 0
    if wanted <= 0:
        wanted = (os.cpu_count() or 2) - 1
    return max(2, min(6, wanted))


def fragment_workers():
    """Fragments decoded at the same time. One per decoder process: a fragment that needs
    two processes (multi-preset mode) simply waits for a free one in Pool.run."""
    return capacity()


class Pool:
    def __init__(self):
        self.clients = [Client() for _ in range(capacity())]
        self.idle = queue.LifoQueue()
        self.closed = threading.Event()
        for client in self.clients:
            self.idle.put(client)

    def run(self, *args):
        client = self.idle.get()
        try:
            if self.closed.is_set():
                raise RuntimeError('Dekoder został zamknięty.')
            return client.run(*args)
        finally:
            self.idle.put(client)

    def warmup(self, env):
        try:
            client = self.idle.get_nowait()
        except queue.Empty:
            return
        try:
            if not self.closed.is_set():
                client.start(env)
        finally:
            self.idle.put(client)

    def close(self):
        self.closed.set()
        for client in self.clients:
            with client.lock:
                client.disabled = True
                client.close()

pool = Pool()
atexit.register(pool.close)

