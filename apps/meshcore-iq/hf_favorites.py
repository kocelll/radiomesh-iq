"""Saved scanner channels grouped into user-defined lists."""
import json

from hf_modes import PASSBANDS
from hf_scan import MAX_RF, MIN_RF, store_path


def channel(group,name,mhz,mode,bandwidth):
    frequency=round(float(mhz.replace(',','.'))*1e6)
    bandwidth=int(bandwidth)
    group,name=group.strip(),name.strip()
    if not group or not name:
        raise ValueError('Wpisz nazwę listy i częstotliwości.')
    if not MIN_RF<=frequency<=MAX_RF or mode not in PASSBANDS:
        raise ValueError('Wybierz tryb i częstotliwość od 0,5 do 1766 MHz.')
    limit=170000 if mode=='WFM' else (1200 if mode=='CW' else 16000)
    if not 500<=bandwidth<=limit:
        raise ValueError(f'Pasmo filtra: od 500 do {limit} Hz.')
    return dict(group=group,name=name,frequency=frequency,mode=mode,bandwidth=bandwidth)


class Favorites:
    def __init__(self):
        self.path=store_path().with_name('hf-favorites.json')
        self.rows=[]
        try:
            data=json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError,ValueError):
            return
        if not isinstance(data,list):
            return
        for row in data:
            try:
                self.rows.append(channel(row['group'],row['name'],str(row['frequency']/1e6),row['mode'],row['bandwidth']))
            except (KeyError,TypeError,ValueError,OverflowError,AttributeError):
                continue

    def save(self,rows):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temporary=self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
        temporary.replace(self.path)
        self.rows=rows
