"""Isolated LoRa service; numeric libraries load once, capture state resets."""
import contextlib
import json
import os
import sys
import traceback
import time
from pathlib import Path


def serve(ipc):
    ipc = Path(ipc)
    with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        import decoder_entry
    base = os.getcwd()
    while ipc.exists():
        request_path = ipc/'request.json'
        if not request_path.exists():
            time.sleep(.01)
            continue
        try:
            request = json.loads(request_path.read_text(encoding='utf-8'))
            request_path.unlink()
            # Apply before reloading: protocol flags and key caches are read at
            # import time. Also remove settings omitted by the next request.
            if 'lora_env' in request:
                for key in list(os.environ):
                    if key.startswith('LORA_'):os.environ.pop(key)
                os.environ.update(request['lora_env'])
            with open(request['log'], 'w', encoding='utf-8') as output:
                with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                    try:
                        cpu_started=time.process_time();wall_started=time.perf_counter()
                        os.chdir(os.path.dirname(request['log']))
                        # Preserve fresh-process semantics, including key and dedup caches.
                        decoder_entry.process_file(request['capture'])
                        result = {'ok': True}
                    except Exception:
                        traceback.print_exc()
                        result = {'ok': False}
                    finally:
                        result['metrics']={'cpu_s':time.process_time()-cpu_started,'wall_s':time.perf_counter()-wall_started,'scope':'decoder_process_active_work'}
                        os.chdir(base)
        except Exception:
            result = {'ok': False, 'error': traceback.format_exc()}
        response = ipc/'response.tmp'
        response.write_text(json.dumps(result), encoding='utf-8')
        response.replace(ipc/'response.json')


if __name__ == '__main__':
    serve(sys.argv[1])
