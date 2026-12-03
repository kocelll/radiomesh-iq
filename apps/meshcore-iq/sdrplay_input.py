"""Isolated SDRplay API host; framed CF32 IPC, bounded queues and graceful stop."""
import json,os,queue,struct,subprocess,sys,threading,time
from pathlib import Path
import numpy as np

def command(action):
    if getattr(sys,'frozen',False):return [sys.executable,'--sdrplay-helper',action]
    return [sys.executable,str(Path(__file__).resolve()),action]

def process(action):
    return subprocess.Popen(command(action),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

def enumerate_devices():
    p=process('list')
    try:out,err=p.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        p.kill();p.communicate();raise RuntimeError('SDRplay: usługa API nie odpowiada.')
    if p.returncode:raise RuntimeError(err.decode('utf-8',errors='replace').strip())
    return json.loads(out)

def stream(cfg,stop,on_block,on_log):
    p=process('stream');blocks=queue.Queue(128);logs=queue.Queue();done=threading.Event()
    def exact(n):
        data=bytearray()
        while len(data)<n:
            part=p.stdout.read(n-len(data))
            if not part:break
            data.extend(part)
        if len(data)!=n:raise EOFError('Niepełny bufor SDRplay.' if data else '')
        return data
    def reader():
        pending=bytearray();target=max(1,min(20000,int(cfg.get('rate',2000000))//100))*8
        try:
            while True:
                n=struct.unpack('<I',exact(4))[0]
                if not 0<n<=32000000 or n%8:raise RuntimeError('SDRplay: błędna ramka I/Q.')
                pending.extend(exact(n))
                while len(pending)>=target:
                    blocks.put_nowait(np.frombuffer(bytes(pending[:target]),dtype='<c8'));del pending[:target]
        except EOFError as e:
            if str(e):logs.put(str(e))
            elif pending:blocks.put_nowait(np.frombuffer(bytes(pending),dtype='<c8'))
        except Exception as e:logs.put(str(e));done.set()
        finally:done.set()
    def logger():
        for line in iter(p.stderr.readline,b''):logs.put(line.decode('utf-8',errors='replace'))
    threading.Thread(target=reader,daemon=True).start();lt=threading.Thread(target=logger,daemon=True);lt.start()
    error='';last=time.monotonic()
    try:
        p.stdin.write((json.dumps(cfg)+'\n').encode());p.stdin.flush()
        while not stop.is_set():
            while not logs.empty():
                line=logs.get();error+=line;on_log(line)
            try:z=blocks.get(timeout=.1)
            except queue.Empty:
                if done.is_set():
                    lt.join(timeout=1)
                    while not logs.empty():
                        line=logs.get();error+=line;on_log(line)
                    raise RuntimeError(error.strip() or 'SDRplay: strumień zakończył się bez próbek.')
                if time.monotonic()-last>20:raise RuntimeError('SDRplay: przekroczono czas oczekiwania na próbki API.')
                continue
            on_block(z);last=time.monotonic()
    finally:
        try:p.stdin.write(b'STOP\n');p.stdin.flush()
        except (OSError,ValueError):pass
        try:p.wait(timeout=6)
        except subprocess.TimeoutExpired:
            p.kill();p.wait();on_log('SDRplay: wymuszone zakończenie API; sprawdź usługę i Bias-Tee przed ponownym startem.\n')
        lt.join(timeout=1)
        while not logs.empty():on_log(logs.get())
        for pipe in (p.stdin,p.stdout,p.stderr):pipe.close()

def stdio():
    # PyInstaller windowed executables have sys.std* == None, but inherit pipe handles.
    if os.name=='nt':
        import ctypes,msvcrt
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.GetStdHandle.argtypes=[ctypes.c_ulong];kernel.GetStdHandle.restype=ctypes.c_void_p
        def fd(number,flags):return msvcrt.open_osfhandle(kernel.GetStdHandle(number&0xffffffff),flags|os.O_BINARY)
        return (os.fdopen(fd(-10,os.O_RDONLY),'rb',buffering=0),os.fdopen(fd(-11,os.O_WRONLY),'wb',buffering=0),os.fdopen(fd(-12,os.O_WRONLY),'wb',buffering=0))
    return sys.stdin.buffer,sys.stdout.buffer,sys.stderr.buffer

def helper_main(action):
    inp,out,err=stdio()
    def log(s):err.write(s.encode('utf-8'));err.flush()
    try:
        import sdrplay_api
        if action=='list':out.write(json.dumps(sdrplay_api.enumerate_devices()).encode());out.flush();return 0
        if action!='stream':raise ValueError('Nieznane polecenie SDRplay.')
        cfg=json.loads(inp.readline());stop=threading.Event()
        def control():inp.readline();stop.set()
        threading.Thread(target=control,daemon=True).start()
        def block(z):
            data=np.asarray(z,dtype='<c8').tobytes();out.write(struct.pack('<I',len(data)));out.write(data);out.flush()
        sdrplay_api.native_stream(cfg,stop,block,log);return 0
    except Exception as e:log(str(e)+'\n');return 1

if __name__=='__main__':sys.exit(helper_main(sys.argv[1]))
