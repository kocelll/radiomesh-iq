"""Receive-only subprocess adapter for kgoba/ft8_lib (MIT)."""
from pathlib import Path
import os,sys,subprocess,tempfile,wave,time,re
import numpy as np

SLOT_SECONDS = {'FT8': 15, 'FT4': 7.5, 'JS8': 15, 'WSPR': 120}
MIN_WAV_SECONDS = {'FT8': 12.5, 'FT4': 5, 'JS8': 13, 'WSPR': 111}
AUDIO_RATE = 12000

def executable():
    override=os.environ.get('RADIOMESH_FT8_DECODER')
    if override:return Path(override).expanduser()
    from platform_paths import resource
    path=resource('ft8/'+('decode_ft8.exe' if os.name=='nt' else 'decode_ft8'))
    if not path.is_file():raise RuntimeError('Brak dekodera FT8. Uruchom build_ft8.py z paczki źródłowej; Windows wymaga całego folderu ft8 obok EXE.')
    return path

def decode_audio(audio,stop=None,*,mode='FT8'):
    exe=executable()
    slot_samples=round(SLOT_SECONDS[mode]*AUDIO_RATE)
    with tempfile.TemporaryDirectory(prefix='radiomesh-ft8-') as folder:
        path=Path(folder)/'000000.wav'
        data=np.nan_to_num(np.asarray(audio).reshape(-1)[:slot_samples]);data=np.clip(data,-1,1)
        with wave.open(str(path),'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(AUDIO_RATE);w.writeframes((data*32767).astype('<i2').tobytes())
        command=[str(exe)]
        if mode=='FT4':command.append('-ft4')
        proc=subprocess.Popen([*command,str(path)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=0x08000000 if os.name=='nt' else 0)
        deadline=time.monotonic()+30
        try:
            while True:
                if stop and stop.is_set():proc.terminate();proc.communicate(timeout=2);return []
                if time.monotonic()>deadline:raise RuntimeError(f'{mode}: przekroczony czas dekodowania 30 s.')
                try:out,err=proc.communicate(timeout=.1);break
                except subprocess.TimeoutExpired:continue
            if proc.returncode:raise RuntimeError(mode+': '+err.decode('utf-8',errors='replace')[-1200:])
            rows=[]
            for line in out.decode('utf-8',errors='replace').splitlines():
                match=re.fullmatch(r'\d{6}\s+([+\-\d.]+)\s+([+\-\d.]+)\s+(\d+)\s+~\s+(.*)',line)
                if match and not match[4].startswith('Error ['):
                    rows.append({'score':float(match[1]),'dt':float(match[2]),'audio_hz':int(match[3]),'text':match[4]})
            return rows
        finally:
            if proc.poll() is None:proc.kill();proc.communicate()

class SlotDecoder:
    def __init__(self,on_text,on_status,stop,live=False,*,mode='FT8'):
        self.on_text=on_text;self.on_status=on_status;self.stop=stop;self.slots=0
        self.mode=mode;self.period=SLOT_SECONDS[mode];self.slot_samples=round(self.period*AUDIO_RATE)
        self.buffer=np.empty(self.slot_samples,dtype=np.float32)
        self.filled=0
        # First live block starts at the next UTC boundary for this mode.
        self.skip=None if live else 0
    def feed(self,a):
        if not len(a):return
        if self.skip is None:
            beginning=time.time()-len(a)/AUDIO_RATE
            self.skip=round((-beginning%self.period)*AUDIO_RATE)
        if self.skip:
            n=min(self.skip,len(a));self.skip-=n;a=a[n:]
            if self.skip:self.on_status(f'{self.mode}: oczekiwanie na następny okres UTC {self.period:g} s.');return
        while len(a) and not self.stop.is_set():
            count=min(len(a),self.slot_samples-self.filled)
            self.buffer[self.filled:self.filled+count]=a[:count]
            self.filled+=count
            a=a[count:]
            if self.filled==self.slot_samples:
                self.decode(self.buffer)
                self.filled=0
    def finish(self):
        if self.filled>=round(MIN_WAV_SECONDS[self.mode]*AUDIO_RATE) and not self.stop.is_set():
            self.decode(self.buffer[:self.filled])
        self.filled=0

class Decoder(SlotDecoder):
    def __init__(self,on_text,on_status,stop,live=False,*,mode='FT8'):
        executable()
        super().__init__(on_text,on_status,stop,live,mode=mode)

    def decode(self,block):
        self.slots+=1;rows=decode_audio(block,self.stop,mode=self.mode)
        for r in rows:self.on_text(f'{r["audio_hz"]} Hz · DT {r["dt"]:+.2f} s · {r["text"]}\n')
        self.on_status(f'{self.mode}: okres {self.slots}, odczytano {len(rows)} wiadomości.')
