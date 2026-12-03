"""Bounded audio clips from confirmed scanner activity."""
import re
import wave
from datetime import datetime

import numpy as np

RATE=48000
MAX_SAMPLES=RATE*60


def folder():
    from platform_paths import user_data
    return user_data()/'scanner-audio'


class Clips:
    def __init__(self,directory,report):
        self.directory=directory
        self.report=report
        self.key=None
        self.parts=[]
        self.size=0
        self.started=None
        self.failed=False

    def feed(self,audio,frequency,mode,name):
        if self.failed:return
        key=(frequency,mode,name)
        if key!=self.key:
            self.close()
            self.key=key
        while len(audio) and not self.failed:
            if not self.parts:self.started=datetime.now()
            count=min(len(audio),MAX_SAMPLES-self.size)
            self.parts.append(audio[:count].copy())
            self.size+=count
            audio=audio[count:]
            if self.size==MAX_SAMPLES:self.close()

    def close(self):
        if not self.parts:return
        frequency,mode,name=self.key
        label=re.sub(r'[^\w.-]+','_',name).strip('._')[:45] or mode
        filename=f'{self.started:%Y-%m-%d_%H-%M-%S_%f}_{round(frequency)}Hz_{mode}_{label}.wav'
        path=self.directory/filename
        temporary=path.with_suffix('.tmp')
        try:
            self.directory.mkdir(parents=True,exist_ok=True)
            audio=np.nan_to_num(np.concatenate(self.parts))
            peak=float(np.max(np.abs(audio)))
            pcm=(np.clip(audio*min(1000,.85/max(peak,1e-8)),-1,1)*32767).astype('<i2')
            with wave.open(str(temporary),'wb') as output:
                output.setparams((1,2,RATE,0,'NONE','not compressed'))
                output.writeframes(pcm.tobytes())
            temporary.replace(path)
        except (OSError,ValueError,wave.Error) as error:
            self.failed=True
            self.report(f'Błąd zapisu klipu audio: {error}')
        else:self.report(f'Zapisano klip: {path.name}')
        finally:
            self.parts.clear()
            self.size=0
            try:temporary.unlink(missing_ok=True)
            except OSError:pass
